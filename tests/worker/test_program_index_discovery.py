import os
from pathlib import Path
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

from apps.features.program_index.backend import discovery


@unittest.skipUnless(os.name == "nt", "Windows program sources")
class ProgramDiscoveryTests(unittest.TestCase):
    def setUp(self):
        # Some test hosts use a directory inside their source checkout as TEMP. Give each
        # synthetic disk a boundary so only the fixture's own project markers apply.
        disk = self.enterContext(tempfile.TemporaryDirectory())
        boundary = Path(disk).resolve()
        # Child fixtures use the same canonical spelling as the index, including
        # when Windows supplies an 8.3 alias for the runner profile in TEMP.
        self.enterContext(patch.object(tempfile, "tempdir", str(boundary)))
        reason = discovery.ScanScope.reason
        def fixture_reason(scope, directory, names=None):
            if directory == boundary or directory in boundary.parents:
                return None
            return reason(scope, directory, names)
        self.enterContext(patch.object(discovery.ScanScope, "reason", fixture_reason))
        self.enterContext(patch.object(discovery, "software_roots", return_value=[]))
        self.enterContext(patch.object(discovery, "registered_locations", return_value=[]))

    def test_refresh_merges_sources_and_preserves_launch_modes(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            exe = root / "tools" / "example.exe"
            exe.parent.mkdir()
            exe.touch()
            (exe.parent / "DOS工具.CoM").touch()
            documents = root / "manual.txt"
            documents.touch()
            menu = root / "menu"
            menu.mkdir()
            for name in ["普通.lnk", "普通副本.lnk", "专用模式.lnk", "文档.lnk", "失效.lnk"]:
                (menu / name).touch()
            arguments = "--profile private-example"

            def metadata(paths, _cancel, **kwargs):
                targets = {
                    "普通": [str(exe), "", "Example.Id"],
                    "普通副本": [str(exe), "", "Example.Id"],
                    "专用模式": [str(exe), arguments, ""],
                    "文档": [str(documents), "", ""],
                    "失效": [str(root / "gone.exe"), "", ""],
                }
                return {
                    "links": [targets[Path(path).stem] for path in paths],
                    "apps": [
                        ["Example", "Example.Id", str(exe), "", "Example.Id"],
                        ["商店应用", "Example.App_123!App", "", "", ""],
                        ["说明书", "Example.Manual", str(documents), "", ""],
                    ],
                    "appErrors": 0,
                }

            with (patch.object(discovery, "_shell_folders", return_value=[("desktop", str(menu))]),
                  patch.object(discovery, "_shell_metadata", side_effect=metadata),
                  patch.object(discovery, "_registry_paths", return_value=[(str(exe), "HKCU/App Paths/example.exe")]),
                  patch.object(discovery, "_walk", wraps=discovery._walk) as walk):
                entries, warnings = discovery.scan([str(exe.parent), str(root)], threading.Event(), lambda *_: None)
                self.assertNotIn(exe.parent, [call.args[0] for call in walk.call_args_list])
                again, _ = discovery.scan([str(root), str(exe.parent)], threading.Event(), lambda *_: None)
                group = next(item for item in entries if item["target"] == str(exe))
                for option in group["entries"]:
                    actual = discovery.validate_launch_entry(option)
                    self.assertEqual(actual, ("shell:AppsFolder\\" if option["kind"] == "app" else "") + option["path"])
                shortcut = next(item for item in group["entries"] if item["kind"] == "shortcut")
                Path(shortcut["path"]).write_bytes(b"changed after scan")
                with self.assertRaisesRegex(ValueError, "重新扫描"):
                    discovery.validate_launch_entry(shortcut)
                with self.assertRaisesRegex(ValueError, "超时"):
                    discovery.validate_launch_entry(shortcut, deadline=time.monotonic() - 1)

            self.assertEqual(warnings, [])
            self.assertEqual(again, entries)
            by_name = {entry["name"]: entry for entry in entries}
            self.assertEqual(set(by_name), {"普通", "商店应用", "DOS工具"})
            self.assertEqual(set(group["sources"]), {"desktop", "registered-app", "directory", "app-path"})
            self.assertEqual(group["iconSource"], str(menu / "普通.lnk"))
            self.assertIn("Example", group["aliases"])
            self.assertEqual({e["name"] for e in group["entries"]}, {"普通", "普通副本", "专用模式", "Example", "example"})
            self.assertEqual(len({e["id"] for e in group["entries"]}), 5)
            self.assertEqual(len(group["legacyIds"]), 2)
            self.assertEqual(by_name["商店应用"]["iconSource"], "shell:AppsFolder\\Example.App_123!App")
            self.assertNotIn(arguments, str(entries))

    def test_default_recursion_prunes_real_projects_dependencies_and_nested_custom_roots(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            for folder, markers in {
                "Product": ["package.json", "resources/app.asar", "Player.exe", "node_modules/a/tool.exe"],
                "Editor": ["Editor.exe", "extensions/sample/package.json"],
                "InstalledGame": ["Game.uproject", "Game.exe", "Config/DefaultGame.ini", "Content/Paks/main.pak"],
                "SourceCheckout": [".git", "release.exe"],
                "Perforce": [".p4config", "Bin/dev.exe"],
                "UnrealProject": ["Sample.uproject", "Config/DefaultEngine.ini", "BuildMe.exe"],
                "Frontend": ["package.json", "package-lock.json", "src/main.ts", "release.exe"],
                "BuildTool": ["App.sln", "helper.exe"],
                "Loose/Tools": ["中文便携工具.exe"],
                "Loose/.cache": ["download.exe"],
                "Workspace/Tool": ["project.exe"],
            }.items():
                for marker in markers:
                    path = root / folder / marker
                    path.parent.mkdir(parents=True, exist_ok=True)
                    path.touch()
            blocked = str(root / "SourceCheckout" / "release.exe")
            with (patch.object(discovery, "software_roots", return_value=[("install-directory", str(root))]),
                  patch.object(discovery, "_shell_folders", return_value=[]),
                  patch.object(discovery, "_registry_paths", return_value=[(blocked, "HKCU/example")]),
                  patch.object(discovery, "_shell_metadata", return_value={"links": [], "apps": [], "appErrors": 0})):
                items, messages = discovery.scan([str(root / "Perforce" / "Bin")],
                                                 threading.Event(), lambda *_: None)
            self.assertEqual({p["name"] for p in items}, {"Player", "Editor", "Game", "中文便携工具"})
            self.assertTrue(any("源码工程" in m for m in messages))
            self.assertTrue(any("依赖、构建或缓存" in m for m in messages))
            with self.assertRaisesRegex(ValueError, "重新扫描"):
                discovery.validate_launch_entry({"kind": "file", "path": blocked, "target": blocked})

    def test_identical_shortcut_names_in_two_folders_and_appid_only_shortcut(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            exe = root / "App.exe"
            exe.touch()
            link_paths = []
            for name in ("工具", "另一个目录"):
                parent = root / name
                parent.mkdir()
                path = parent / "相同名字.lnk"
                path.touch()
                link_paths.append(path)
            app_id = "Example.App"
            def metadata(paths, cancel, *, include_apps=True, **kwargs):
                return {"links": [["", "", app_id] for _ in paths], "appErrors": 0,
                        "apps": [["App", app_id, str(exe), "", app_id]] if include_apps else []}
            with (patch.object(discovery, "_shell_folders", return_value=[]),
                  patch.object(discovery, "_registry_paths", return_value=[]),
                  patch.object(discovery, "_shell_metadata", side_effect=metadata)):
                groups, _ = discovery.scan([temp], threading.Event(), lambda *_: None)
                self.assertEqual(len(groups), 1)
                shortcuts = [option for option in groups[0]["entries"] if option["kind"] == "shortcut"]
                self.assertEqual({option["name"] for option in shortcuts}, {"相同名字"})
                self.assertEqual(len({option["id"] for option in shortcuts}), 2)
                self.assertEqual({option["location"] for option in shortcuts}, set(map(str, link_paths)))
                for option in shortcuts:
                    self.assertEqual(discovery.validate_launch_entry(option), option["path"])
                # Only the Shell registration changed. Neither the shortcut nor its bytes changed.
                exe.unlink()
                with self.assertRaisesRegex(ValueError, "重新扫描"):
                    discovery.validate_launch_entry(shortcuts[0])

    def test_scan_root_rejects_unc_and_device_paths_before_filesystem_access(self):
        with (patch.object(discovery, "_drive_roots", return_value=["C:\\"]),
              patch.object(discovery, "_check_tree_path") as check):
            for root in (r"\\server\share", r"\\?\C:\tools", r"\\.\C:", "C:relative", r"Z:\tools",
                         r"C:\tools:stream", r"C:\NUL", "C:\\a\x00b"):
                with self.subTest(root=root), self.assertRaises(ValueError):
                    discovery.validate_root(root)
            check.assert_not_called()

    def test_fixed_drive_root_allowed_and_junction_is_not_followed(self):
        import _winapi
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            self.assertEqual(discovery.validate_root(root.anchor), root.anchor)
            scan_root = root / "apps"
            external = root / "outside"
            scan_root.mkdir()
            external.mkdir()
            (external / "other.exe").touch()
            _winapi.CreateJunction(str(external), str(scan_root / "junction"))
            with self.assertRaises(ValueError):
                discovery.validate_root(str(scan_root / "junction"))
            issues = []
            found = list(discovery._walk(scan_root, {".exe"}, threading.Event(), issues.append))
            self.assertEqual(found, [])
            self.assertTrue(issues)

    def test_cancel_interrupts_walk_and_aborts_result(self):
        with tempfile.TemporaryDirectory() as temp:
            for index in range(3):
                (Path(temp) / f"{index}.exe").touch()
            cancel = threading.Event()
            walk = discovery._walk(Path(temp), {".exe"}, cancel, lambda _: None)
            next(walk)
            cancel.set()
            with self.assertRaises(discovery.ScanCancelled):
                next(walk)
            with self.assertRaises(discovery.ScanCancelled):
                discovery.scan([], cancel, lambda *_: None)

    def test_no_usable_source_preserves_failure(self):
        with (patch.object(discovery, "_shell_folders", return_value=[]),
              patch.object(discovery, "_shell_metadata", side_effect=OSError()),
              patch.object(discovery, "_registry_paths", return_value=[])):
            with self.assertRaisesRegex(RuntimeError, "Windows Shell"):
                discovery.scan([], threading.Event(), lambda *_: None)
