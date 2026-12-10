import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))

from ue_launcher import catalog, p4


class CatalogTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        self.file = self.root / "branch A" / "Project" / "MyGame.uproject"
        self.file.parent.mkdir(parents=True)
        self.file.write_text(json.dumps({"FileVersion": 3, "EngineAssociation": ""}), encoding="utf8")
        settings = patch.object(p4, "_setting", side_effect=lambda name, *_: "ssl:example.invalid:1666" if name == "P4PORT" else "")
        settings.start()
        self.addCleanup(settings.stop)

    def make(self, root, name, data=""):
        result = root / name
        result.parent.mkdir(parents=True, exist_ok=True)
        result.write_text(data, encoding="utf8")
        return result

    def image(self, root, name):
        path = self.make(root, name)
        if name.endswith(".exe"):
            path.write_bytes(b"MZ" + bytes(58) + (64).to_bytes(4, "little") + b"PE\0\0")
        else:
            path.write_bytes(b"\x7fELF" + bytes(60))
        return path

    def test_source_engine_and_distinct_workspace_id(self):
        engine = self.file.parents[1] / "Engine"
        self.make(engine, "Binaries/Win64/UnrealEditor.exe")
        self.make(self.file.parent, "Source/Play.Target.cs", "Type = TargetType.Game;")
        self.make(self.file.parent, "Source/MyGameServer.Target.cs", "Type = TargetType.Server;")
        with patch.object(catalog, "_rules", side_effect=AssertionError("synchronous registration must not scan source")):
            quick = catalog.descriptor_info(str(self.file))
            self.assertEqual(quick["engineRoot"], str(engine))
            self.assertNotIn("targetRules", quick)
        project = catalog.inspect_project(str(self.file))
        self.assertEqual(project["engineRoot"], str(engine))
        self.assertEqual(project["buildTargets"]["client"], "Play")
        self.assertEqual(project["buildTargets"]["server"], "MyGameServer")
        other = self.make(self.root, "branch B/Project/MyGame.uproject", '{"FileVersion":3}')
        self.assertNotEqual(project["id"], catalog.inspect_project(str(other))["id"])
        invalid = self.make(self.root, "broken.uproject", "{}")
        with self.assertRaisesRegex(ValueError, "FileVersion"):
            catalog.inspect_project(str(invalid))

    def test_registered_engine_and_manual_override(self):
        self.file.write_text('{"FileVersion":3,"EngineAssociation":"5.6"}', encoding="utf8")
        installed = self.root / "UE_5.6" / "Engine"
        self.make(installed, "Build/BatchFiles/Build.bat")
        self.make(self.file.parents[1], "Engine/Binaries/Win64/UnrealEditor.exe")
        with patch.object(catalog, "_registered_engine", return_value=installed) as registered:
            self.assertEqual(catalog.inspect_project(str(self.file))["engineRoot"], str(installed))
            registered.assert_called_once_with("5.6")
            self.assertEqual(catalog.inspect_project(str(self.file), str(installed.parent))["engineRoot"], str(installed))
            with self.assertRaisesRegex(ValueError, "引擎"):
                catalog.inspect_project(str(self.file), str(self.root / "missing"))
        with patch.object(catalog, "_registered_engine", return_value=None):
            self.assertEqual(catalog.inspect_project(str(self.file))["engineRoot"], "")
        self.file.write_text('{"FileVersion":3,"EngineAssociation":"../../UE_5.6"}', encoding="utf8")
        self.assertEqual(catalog.inspect_project(str(self.file))["engineRoot"], str(installed))

    def test_loose_packages_and_deduplication(self):
        win = self.file.parent / "Saved" / "StagedBuilds" / "Windows"
        linux = self.root / "my archives" / "LinuxServer"
        for root in (win, linux):
            self.make(root, "MyGame/Content/Maps/Startup.umap")
        entry = self.image(win, "MyGame.exe")
        self.image(win, "MyGame/Binaries/Win64/MyGame-Win64-Shipping.exe")
        self.make(win, "MyGame/Binaries/Win64/CrashReportClient.exe")
        self.make(win, "Engine/Binaries/Win64/UnrealEditor.exe")
        self.make(linux, "MyGameServer.sh")
        self.image(linux, "MyGame/Binaries/Linux/MyGameServer-Linux-Test")
        other = self.root / "my archives" / "WrongProject"
        self.make(other, "MyGame.exe")
        self.make(other, "Other/Content/Maps/Startup.umap")
        project = catalog.inspect_project(str(self.file))
        targets = catalog.list_targets(project, [str(win), str(self.root / "my archives")])
        self.assertEqual(len(targets), 2)
        windows = next(t for t in targets if t["platform"] == "Win64")
        self.assertEqual((windows["executable"], windows["configuration"]), (str(entry), "Shipping"))
        server = next(t for t in targets if t["platform"] == "Linux")
        self.assertEqual((server["kind"], server["configuration"], server["runnable"]), ("server", "Test", False))
        self.assertEqual(catalog.list_targets(project, [str(linux)], include_defaults=False), [server])

    def test_only_bootstrap_truncated_inner_and_blueprint_generic(self):
        package = self.root / "Archive" / "Windows"
        self.make(package, "MyGame/Content/maps/test.umap")
        entry = self.image(package, "MyGame.exe")
        project = catalog.inspect_project(str(self.file))
        def current():
            result = catalog.list_targets(project, [str(package)], include_defaults=False)
            self.assertEqual(len(result), 1)
            return result[0]
        self.assertFalse(current()["runnable"])
        self.assertTrue(current()["issue"])
        broken = self.make(package, "MyGame/Binaries/Win64/MyGame.exe", "MZ")
        self.assertFalse(current()["runnable"])
        broken.unlink()
        self.image(package, "MyGame/Binaries/Win64/UnrealGame-Win64-Shipping.exe")
        self.assertFalse(current()["issue"])
        self.assertEqual(current()["executable"], str(entry))

    def test_p4_discovery_respects_mapping_host_and_disk(self):
        def fake(arguments, **kwargs):
            if arguments[0] == "info":
                return [{"userName": "user", "clientName": "here", "clientHost": "test-host"}]
            if arguments[0] == "clients":
                return [{"client": "here", "Host": "test-host", "Stream": "//test/main"},
                        {"client": "away", "Host": "elsewhere.invalid"}]
            self.assertEqual(arguments[:4], ["fstat", "-Rh", "-T", "clientFile,depotFile"])
            self.assertEqual(kwargs["options"], ["-p", "ssl:example.invalid:1666", "-u", "user", "-c", "here"])
            return [{"clientFile": str(self.file)}, {"clientFile": str(self.root / "missing.uproject")}]
        with patch.object(p4, "_query", side_effect=fake):
            found = p4.discover_projects()
        self.assertFalse(found["warnings"])
        self.assertEqual(len(found["projects"]), 1)
        self.assertEqual(found["projects"][0]["stream"], "//test/main")
        self.assertEqual(found["projects"][0]["path"], str(self.file))

    def test_discovery_pins_endpoint_and_user_across_client_config_directories(self):
        seed = self.root / "seed"
        other = self.file.parents[1]
        self.make(seed, ".p4config", "P4PORT=ssl:example.invalid:1666")
        self.make(other, ".p4config", "P4PORT=elsewhere.invalid:1666")
        def fake(arguments, **kw):
            self.assertEqual(kw["config"], ".p4config")
            self.assertEqual(kw["options"][:2], ["-p", "ssl:example.invalid:1666"])
            if arguments[0] == "info":
                self.assertEqual(kw["cwd"], str(seed))
                return [{"clientName": "here", "clientHost": "local", "userName": "from-seed"}]
            self.assertEqual(kw["options"][2:4], ["-u", "from-seed"])
            if arguments[0] == "clients":
                self.assertEqual(kw["cwd"], str(seed))
                return [{"client": "here", "Root": str(other), "Host": "local"}]
            self.assertEqual(kw["cwd"], str(other))
            self.assertEqual(kw["options"][-2:], ["-c", "here"])
            return [{"clientFile": str(self.file)}]
        with patch.object(p4, "_query", side_effect=fake):
            self.assertEqual(catalog.discover_projects(str(seed))["projects"][0]["path"], str(self.file))
        self.assertTrue(catalog.discover_projects(str(seed / "missing"))["warnings"])

    def test_p4_offline_and_read_only_update_preview(self):
        project = {"path": str(self.file), "client": "here"}
        with patch.object(p4, "_query", side_effect=p4.P4Error("offline")):
            self.assertIn("offline", p4.discover_projects()["warnings"])
            self.assertIn("未知", p4.p4_status(project))
        responses = [[{"clientName": "here", "clientStream": "//new/branch"}],
                     [{"clientFile": str(self.file), "haveRev": "3"}],
                     [{"depotFile": "//d/project/file"}], [{"action": "updated"}]]
        with patch.object(p4, "_query", side_effect=responses) as query:
            value = catalog.p4_snapshot(dict(project, stream="//old/branch"))
            self.assertTrue(value["verified"])
            self.assertEqual(value["stream"], "//new/branch")
            self.assertIn("有可同步更新", value["status"])
            self.assertIn("本地改动", value["status"])
            self.assertEqual(query.call_args.args[0][:4], ["sync", "-n", "-m", "1"])

    def test_manual_and_discovered_p4_identity_require_descriptor_on_have_list(self):
        project = {"path": str(self.file)}
        current = [{"clientName": "default", "clientStream": "//streams/default"}]
        mapped = [{"clientFile": str(self.file), "haveRev": "7"}]
        with patch.object(p4, "_query", side_effect=[current, [], mapped, [{"Client": "saved", "Stream": "//now"}], [], []]):
            value = catalog.p4_snapshot(dict(project, client="saved", stream="//before"))
            self.assertEqual((value["client"], value["stream"], value["verified"]), ("saved", "//now", True))
        with patch.object(p4, "_query", side_effect=[current, mapped, [], []]):
            value = catalog.p4_snapshot(project)
            self.assertEqual((value["client"], value["stream"], value["verified"]), ("default", "//streams/default", True))
        for record in ({"clientFile": str(self.file), "haveRev": "0"},
                       {"clientFile": str(self.root / "wrong.uproject"), "haveRev": "4"}):
            with patch.object(p4, "_query", side_effect=[current, [record]]):
                value = catalog.p4_snapshot(project)
                self.assertEqual((value["client"], value["stream"], value["verified"]), ("", "", False))
        with patch.object(p4, "_query", side_effect=[current, mapped, p4.P4Error("preview unavailable")]):
            value = catalog.p4_snapshot(project)
            self.assertTrue(value["verified"])
            self.assertIn("未知", value["status"])

    def test_queued_job_checks_only_its_workspace_and_stream_binding(self):
        project = {"path": str(self.file), "client": "shared", "stream": "//branches/A"}
        mapped = [{"clientFile": str(self.file), "haveRev": "5"}]
        for stream, ok in (("//branches/A", True), ("//branches/B", False)):
            with patch.object(p4, "_query", side_effect=[[{"clientName": "shared", "clientStream": stream}], mapped]) as query:
                if ok:
                    p4.assert_binding(project)
                else:
                    with self.assertRaisesRegex(ValueError, "分支"):
                        p4.assert_binding(project)
                self.assertEqual([call.args[0][0] for call in query.call_args_list], ["info", "fstat"])
        with patch.object(p4, "_query", side_effect=p4.P4Error("offline")):
            with self.assertRaisesRegex(ValueError, "无法重新确认"):
                p4.assert_binding(project)


if __name__ == "__main__":
    unittest.main()
