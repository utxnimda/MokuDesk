import base64
import io
import os
import sqlite3
import tempfile
import threading
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from apps.features.program_index.backend import app_versions, discovery, icons, launcher
from apps.features.program_index.backend.catalog import automatic_category
from apps.features.program_index.backend.service import ProgramIndex, register
from opendesk_worker.protocol import ProtocolError, Request, success_response, write_response
from opendesk_worker.registry import MethodRegistry


def program(char, name, target, sources):
    return {"id": char * 64, "name": name, "target": target, "sources": sources}


class ProgramIndexTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.directory = Path(temp.name)
        self.service = ProgramIndex(self.directory)
        self.addCleanup(self.service.close)
        self.drives = patch.object(discovery, "list_fixed_drives", return_value=[])
        self.drives.start()
        self.addCleanup(self.drives.stop)
        self.chrome = program("a", "Google Chrome", r"C:\Apps\chrome.exe", ["start-menu", "app-path"])
        self.other = program("b", "便携软件", r"D:\测试\Tool.exe", ["directory"])

    def refresh(self, entries, warnings=()):
        with patch.object(discovery, "scan", return_value=(entries, list(warnings))):
            self.service.scan({})
            self.service.thread.join(3)
        self.assertEqual(self.service.state({})["scan"]["status"], "completed")

    def test_filter_paging_and_persistent_category_for_returning_program(self):
        self.refresh([self.chrome, self.other], ["一个来源无法访问"])
        result = self.service.query({"search": "CHROME", "source": "app-path", "category": "网页浏览"})
        self.assertEqual([(row["name"], row["manual"]) for row in result["items"]], [("Google Chrome", False)])
        self.assertEqual(self.service.query({"search": "测试 tool.EXE"})["items"][0]["id"], self.other["id"])
        self.assertEqual(self.service.query({"offset": 1, "limit": 1})["items"][0]["name"], "便携软件")
        self.assertEqual(self.service.query({"source": "desktop"})["total"], 0)
        self.assertEqual(self.service.state({})["warnings"], ["一个来源无法访问"])

        self.service.categorize({"id": self.other["id"], "category": "日常工具"})
        self.refresh([])
        self.refresh([self.other])
        reopened = ProgramIndex(self.directory)
        self.addCleanup(reopened.close)
        self.assertEqual(reopened.query({"category": "日常工具"})["items"][0]["manual"], True)
        reset = reopened.categorize({"id": self.other["id"], "category": None})
        self.assertEqual(reset, {"category": "未分类", "manual": False})
        self.assertNotIn("日常工具", {item["name"] for item in reopened.query({})["categories"]})

    def test_cancel_preserves_snapshot_and_accepts_category_edit_while_scanning(self):
        self.refresh([self.other])
        original = self.service.state({})["updatedAt"]
        entered = threading.Event()
        stop = threading.Event()
        self.addCleanup(stop.set)

        def scan(_roots, cancel, progress):
            progress("directory", 1)
            entered.set()
            stop.wait(3)
            self.assertTrue(cancel.is_set())
            return [self.chrome], []

        with patch.object(discovery, "scan", side_effect=scan) as mock:
            self.service.scan({})
            self.assertTrue(entered.wait(3))
            self.assertEqual(self.service.scan({})["scan"]["stage"], "directory")
            self.assertEqual(mock.call_count, 1)
            self.service.categorize({"id": self.other["id"], "category": "常用"})
            with self.assertRaises(ProtocolError):
                self.service.roots({"roots": []})
            self.assertEqual(self.service.cancel({})["scan"]["status"], "cancelling")
            stop.set()
            self.service.thread.join(3)
        self.assertEqual(self.service.state({})["scan"]["status"], "cancelled")
        self.assertEqual(self.service.state({})["updatedAt"], original)
        self.assertEqual(self.service.query({"category": "常用"})["total"], 1)

    def test_discovery_failure_and_invalid_replacement_leave_previous_snapshot(self):
        self.refresh([self.other])
        with patch.object(discovery, "scan", side_effect=RuntimeError("无法读取程序来源。")):
            self.service.scan({})
            self.service.thread.join(3)
        self.assertEqual(self.service.state({})["scan"]["error"], "无法读取程序来源。")
        with patch.object(discovery, "scan", return_value=([self.chrome, self.chrome], [])):
            self.service.scan({})
            self.service.thread.join(3)
        self.assertEqual(self.service.state({})["scan"]["status"], "failed")
        self.assertEqual(self.service.query({})["items"][0]["name"], self.other["name"])

    def test_two_large_snapshots_work_with_unusable_system_temp(self):
        # Large enough for SQLite's statement journal to spill under FILE temp_store.
        # Windows GetTempPath accepts this name even though the directory is absent.
        missing = str(self.directory / "unavailable-temp")
        with patch.dict(os.environ, TEMP=missing, TMP=missing):
            entries = [
                {"id": f"{i:064x}", "name": f"工具 {i}",
                 "target": "C:\\Programs\\" + ("folder\\" * 30) + f"tool{i}.exe", "sources": ["directory"]}
                for i in range(600)
            ]
            self.refresh(entries)
            self.service.categorize({"id": entries[0]["id"], "category": "常用工具"})
            self.refresh(entries + [self.other])
            self.assertEqual(self.service.state({})["count"], 601)
            self.assertEqual(self.service.query({"category": "常用工具"})["items"][0]["id"], entries[0]["id"])

    def test_roots_and_stale_refresh_from_another_worker(self):
        self.refresh([self.other])
        with patch.object(discovery, "validate_root", side_effect=lambda path: path):
            self.service.roots({"roots": [r"D:\Apps", r"d:\apps"]})
        self.assertEqual(len(ProgramIndex(self.directory).state({})["roots"]), 1)
        def change_roots(_roots, _cancel, _progress):
            ProgramIndex(self.directory).roots({"roots": []})
            return [self.chrome], []
        with patch.object(discovery, "scan", side_effect=change_roots):
            self.service.scan({})
            self.service.thread.join(3)
        self.assertEqual(self.service.state({})["scan"]["status"], "failed")
        self.assertEqual(self.service.query({})["items"][0]["id"], self.other["id"])

    def test_only_declared_methods_and_bounded_inputs(self):
        registry = MethodRegistry()
        register(registry)
        with patch.dict(os.environ, OPENDESK_MODULE_DATA_DIR=str(self.directory)):
            for method, params in [
                ("programs.scan", {"path": "anything"}),
                ("programs.roots", {"roots": "not an array"}),
                ("programs.query", {"limit": True}),
                ("programs.query", {"offset": -1}),
                ("programs.query", {"source": []}),
                ("programs.query", {"category": "a" * 33}),
                ("programs.categorize", {"id": self.other["id"], "category": " "}),
                ("programs.categorize", {"id": "bad-id", "category": None}),
                ("programs.icons", {"ids": []}),
                ("programs.icons", {"ids": [f"{i:064x}" for i in range(13)]}),
                ("programs.icons", {"ids": ["bad-id"]}),
                ("programs.icons", {"ids": "not-a-list"}),
                ("programs.launch", {"path": "test.exe"}),
                ("programs.launch", {"id": self.other["id"], "entryId": r"C:\Temp\tool.exe"}),
                ("programs.launch", {"id": self.other["id"], "entryId": self.chrome["id"], "args": "/extra"}),
                ("programs.launch", {"id": self.other["id"], "entryId": self.chrome["id"], "versionLabel": "1.0"}),
                ("programs.entries", {"id": self.other["id"], "limit": 13}),
                ("programs.entries", {"id": self.other["id"], "offset": False}),
                ("programs.families", {"limit": 13}),
                ("programs.families", {"source": "not a source"}),
                ("programs.installations", {"id": "abc"}),
                ("programs.installations", {"id": self.other["id"], "path": self.other["target"]}),
            ]:
                with self.subTest(method=method, params=params), self.assertRaises(ProtocolError):
                    registry.dispatch(Request("request", method, params))
            self.assertEqual(registry.dispatch(Request("state", "programs.state", {})).value["count"], 0)

    def test_grouped_alias_search_paging_and_launch_selects_only_the_indexed_entry(self):
        entries = [
            {"id": f"{i:064x}", "name": f"快捷方式 {i}", "kind": "shortcut",
             "location": f"C:\\桌面\\配置 {i}.lnk", "path": f"C:\\桌面\\配置 {i}.lnk",
             "target": self.chrome["target"], "sources": ["desktop"], "signature": "private signature"}
            for i in range(15)
        ]
        grouped = dict(self.chrome, entries=entries, aliases=["浏览器旧别名"], sources=["desktop", "install-directory"])
        self.refresh([grouped, self.other])
        for match in ("浏览器旧别名", "快捷方式 14", "配置 14.lnk"):
            rows = self.service.query({"search": match, "source": "install-directory"})
            self.assertEqual(rows["total"], 1)
            self.assertEqual(rows["items"][0]["entryCount"], 15)
            self.assertEqual(rows["items"][0]["defaultEntryId"], entries[0]["id"])
        page = self.service.entries({"id": grouped["id"], "offset": 12, "limit": 2})
        self.assertEqual(page["total"], 15)
        self.assertEqual([row["id"] for row in page["items"]], [entry["id"] for entry in entries[12:14]])
        self.assertEqual(set(page["items"][0]), {"id", "name", "kind", "path", "sources"})
        with patch.object(launcher, "launch_entry") as launch:
            with self.assertRaises(ProtocolError):
                self.service.launch({"id": self.other["id"], "entryId": entries[12]["id"]})
            launch.assert_not_called()
            self.assertEqual(self.service.launch({"id": grouped["id"], "entryId": entries[12]["id"]}),
                             {"status": "requested"})
            launch.assert_called_once_with(entries[12])
            launch.side_effect = ValueError("快捷方式已变更，请刷新索引。")
            with self.assertRaisesRegex(ProtocolError, "快捷方式已变更") as failure:
                self.service.launch({"id": grouped["id"], "entryId": entries[12]["id"]})
            self.assertEqual(failure.exception.code, "LAUNCH_FAILED")
            self.refresh([self.other])
            with self.assertRaises(ProtocolError):
                self.service.launch({"id": grouped["id"], "entryId": entries[12]["id"]})
            self.assertEqual(launch.call_count, 2)

    def test_family_filter_and_version_paging_preserve_installation_identity_and_categories(self):
        family = "f" * 64
        old = dict(program("1", "工具", r"C:\工具旧版\tool.exe", ["desktop"]), aliases=["仓库别名"])
        new = program("2", "工具", r"D:\更新\tool.exe", ["directory"])
        copy = program("3", "工具", r"E:\备份\tool.exe", ["directory"])
        versions = {old["id"]: ("2.9", "002.009"), new["id"]: ("2.10", "002.010"),
                    copy["id"]: ("2.10", "002.010")}
        def describe(item):
            if item["id"] not in versions:
                return dict(familyKey=item["id"], familyName=item["name"], versionLabel="", versionSort="")
            label, key = versions[item["id"]]
            return dict(familyKey=family, familyName="软件家族", versionLabel=label, versionSort=key)
        with patch.object(app_versions, "describe_installation", side_effect=describe):
            self.refresh([old, new, copy, self.other])
            self.assertEqual((self.service.state({})["familyCount"], self.service.state({})["count"]), (2, 4))
            self.service.categorize({"id": old["id"], "category": "归档"})
            self.refresh([copy, self.other, new, old])
        result = self.service.families({"search": "软件家族"})
        self.assertEqual(result["total"], 1)
        row = result["items"][0]
        self.assertEqual((row["id"], row["name"], row["installationCount"], row["knownVersionCount"], row["matchedCount"]),
                         (family, "软件家族", 3, 2, 3))
        self.assertEqual((row["representative"]["id"], row["representative"]["versionLabel"]), (new["id"], "2.10"))
        counts = {c["name"]: c["count"] for c in result["categories"]}
        self.assertEqual((counts["归档"], counts["未分类"]), (1, 2))
        for filters in ({"search": "仓库别名"}, {"search": "2.9"}, {"category": "归档"}, {"source": "desktop"}):
            with self.subTest(filters=filters):
                found = self.service.families(filters)["items"][0]
                self.assertEqual((found["matchedCount"], found["knownVersionCount"]), (1, 2))
                self.assertEqual(found["representative"]["id"], old["id"])
                installs = self.service.installations({"id": family, **filters})
                self.assertEqual((installs["total"], installs["items"][0]["id"]), (1, old["id"]))
                self.assertTrue(installs["items"][0]["manual"])
        self.assertEqual(self.service.families({"category": "归档", "search": "2.10"})["total"], 0)
        installations = self.service.installations({"id": family, "search": "2.10", "offset": 1, "limit": 1})
        self.assertEqual((installations["total"], installations["items"][0]["id"]), (2, copy["id"]))
        self.assertEqual(self.service.query({})["total"], 4)

    @unittest.skipUnless(os.name == "nt", "Windows launcher")
    def test_selected_installation_is_rechecked_before_any_entry_is_dispatched(self):
        family_id = "f" * 64
        version = dict(familyKey=family_id, familyName="示例", versionLabel="1.2", versionSort="1.2")
        exe = self.other["target"]
        options = [
            {"id": "1" * 64, "name": "应用", "path": exe, "location": exe, "kind": "file"},
            {"id": "2" * 64, "name": "快捷方式", "path": r"C:\Tools\Alias.lnk",
             "location": r"C:\Tools\Alias.lnk", "kind": "shortcut"},
        ]
        with patch.object(app_versions, "describe_installation", return_value=version):
            self.refresh([dict(self.other, entries=options)])
        with patch.object(discovery, "validate_launch_entry", side_effect=lambda entry, **_: entry["path"]), \
             patch.object(launcher.subprocess, "run") as dispatch:
            dispatch.return_value.returncode = 0
            for option in options:
                params = {"id": self.other["id"], "entryId": option["id"]}
                for observed in (dict(version, versionLabel="1.3"), dict(version, versionLabel=""),
                                 dict(version, familyKey="e" * 64)):
                    with self.subTest(kind=option["kind"], observed=observed), \
                         patch.object(app_versions, "describe_installation", return_value=observed) as read:
                        with self.assertRaisesRegex(ProtocolError, "刷新索引") as failure:
                            self.service.launch(params)
                        self.assertEqual(failure.exception.code, "LAUNCH_FAILED")
                        read.assert_called_once_with(dict(id=self.other["id"], name=self.other["name"], target=exe,
                                                          familyKey=family_id, versionLabel="1.2"))
                        dispatch.assert_not_called()
                with patch.object(app_versions, "describe_installation", return_value=version) as read:
                    self.assertEqual(self.service.launch(params), {"status": "requested"})
                    read.assert_called_once()
                    dispatch.assert_called_once()
                    dispatch.reset_mock()

    def test_legacy_schema_refresh_invalidates_family_metadata_for_reused_installation_id(self):
        info = dict(familyKey="f" * 64, familyName="合并软件", versionLabel="4.0", versionSort="4")
        with patch.object(app_versions, "describe_installation", return_value=info):
            self.refresh([self.chrome, self.other])
        self.assertEqual(self.service.state({})["familyCount"], 1)
        with closing(sqlite3.connect(self.service.catalog.path)) as db, db:
            # Old packages keep writing their schema 1 table even after a downgrade.
            db.execute("DELETE FROM programs")
            db.execute("INSERT INTO programs VALUES (?, ?, ?, ?, ?, ?, ?)",
                       (self.chrome["id"], "旧软件", self.chrome["target"], "[]", "未分类", "未分类", "旧软件"))
            db.execute("UPDATE snapshot SET item_count = 1, revision = revision + 1")
        self.assertEqual(self.service.installations({"id": info["familyKey"]}), {"total": 0, "items": []})
        row = self.service.families({})["items"][0]
        self.assertEqual((row["id"], row["installationCount"], row["representative"]["versionLabel"]),
                         (self.chrome["id"], 1, ""))

    def test_grouped_refresh_inherits_ranked_old_category_without_destroying_previous_overrides(self):
        old_a = program("c", "同一程序（工作）", self.chrome["target"], ["desktop"])
        old_b = program("d", "同一程序（生活）", self.chrome["target"], ["start-menu"])
        self.refresh([old_a, old_b])
        self.assertIsNone(self.service.query({})["items"][0]["defaultEntryId"])
        self.service.categorize({"id": old_a["id"], "category": "工作"})
        self.service.categorize({"id": old_b["id"], "category": "生活"})
        record = {"id": "1" * 64, "name": "浏览器", "kind": "file", "path": self.chrome["target"],
                  "location": self.chrome["target"], "sources": ["install-directory"]}
        grouped = dict(self.chrome, entries=[record], legacyIds=[self.chrome["id"], old_b["id"], old_a["id"]])
        self.refresh([grouped])
        self.assertEqual(self.service.query({})["items"][0]["category"], "生活")
        self.assertIn("1 个程序合并前", self.service.state({})["warnings"][0])
        self.service.categorize({"id": self.chrome["id"], "category": None})
        self.refresh([grouped])
        self.assertFalse(self.service.query({})["items"][0]["manual"])
        with closing(sqlite3.connect(self.service.catalog.path)) as db, db:
            old_categories = dict(db.execute("SELECT id, category FROM overrides"))
            self.assertEqual(old_categories, {old_a["id"]: "工作", old_b["id"]: "生活"})
            self.assertEqual(db.execute("PRAGMA user_version").fetchone()[0], 1)
            # A schema-1 worker replaces just its public programs table. The
            # previous version's launch details must not remain usable.
            db.execute("DELETE FROM programs")
            db.execute("INSERT INTO programs VALUES (?, ?, ?, ?, ?, ?, ?)",
                       (self.chrome["id"], "旧快照", self.chrome["target"], "[]", "未分类", "未分类", "旧快照"))
        self.assertEqual(self.service.entries({"id": self.chrome["id"]}), {"items": [], "total": 0})
        with self.assertRaises(ProtocolError):
            self.service.launch({"id": self.chrome["id"], "entryId": record["id"]})

    def test_full_pages_with_long_unicode_paths_and_maximum_icons_fit_worker_frames(self):
        # A registered Shell display name can be much larger than a file basename.
        target = "C:\\" + "路" * 32750 + ".exe"
        name = "🛠" * 5000
        source = ["install-directory"]
        entries = [{"id": f"{i:064x}", "name": name, "kind": "file", "path": target,
                    "location": target, "target": target, "sources": source} for i in range(12)]
        programs = [dict(id=f"{i + 12:064x}", name=name, target=target, sources=source,
                         entries=entries if i == 0 else []) for i in range(12)]
        self.refresh(programs)
        icon = "data:image/png;base64," + base64.b64encode(bytes(icons.MAX_PNG_BYTES)).decode()
        with closing(sqlite3.connect(self.service.catalog.path)) as db, db:
            db.execute("INSERT INTO icon_cache VALUES (?, ?)", ("bounded-key", icon))
        with patch.object(icons, "resolve_candidates", return_value=("bounded-key", [])):
            results = [self.service.query({}), self.service.families({}),
                       self.service.entries({"id": programs[0]["id"]})]
        for result in results:
            self.assertEqual(len(result["items"]), 12)
            write_response(io.BytesIO(), success_response("a" * 128, result))
        self.assertEqual(results[0]["items"][0]["target"], target)
        self.assertEqual(self.service.catalog.launch_record(programs[0]["id"], entries[0]["id"])["name"], name)

    def test_uninstallers_are_categorized_separately_with_highest_priority(self):
        cases = [
            ("Uninstall Node.js", r"C:\Windows\SysWOW64\msiexec.exe", "卸载程序"),
            ("卸载微信", r"C:\Program Files\Tencent\WeChat\Uninstall.exe", "卸载程序"),
            ("Uninstall Visual Studio Code", r"C:\Apps\VSCode\unins000.exe", "卸载程序"),
            ("英雄联盟卸载", r"D:\Games\LOL\uninst.exe", "卸载程序"),
            ("网易云音乐", r"C:\Program Files\NetEase\CloudMusic\UnInstall.exe", "卸载程序"),
            ("反安装组件", r"D:\Apps\Tool\tool.exe", "卸载程序"),
            ("旧版清理", r"D:\Apps\Legacy\unwise32.exe", "卸载程序"),
            # Non-uninstallers must not be misclassified even if installer or parent folder mentions uninstall.
            ("Visual Studio Installer", r"C:\Program Files\Visual Studio\Installer\setup.exe", "开发工具"),
            ("便携工具", r"D:\MyUninstallNotes\helper.exe", "未分类"),
        ]
        for name, target, expected in cases:
            with self.subTest(name=name, target=target):
                self.assertEqual(automatic_category(name, target), expected)

        uninstaller = program("c", "卸载 Google Chrome", r"C:\Apps\Chrome\unins000.exe", ["start-menu"])
        self.refresh([self.chrome, uninstaller])
        result = self.service.query({"category": "卸载程序"})
        self.assertEqual([row["name"] for row in result["items"]], ["卸载 Google Chrome"])
        category_names = [item["name"] for item in result["categories"]]
        self.assertIn("卸载程序", category_names)
        self.assertLess(category_names.index("系统工具"), category_names.index("卸载程序"))
        self.assertLess(category_names.index("卸载程序"), category_names.index("未分类"))
        # Manual override still works and resetting restores 卸载程序.
        self.service.categorize({"id": uninstaller["id"], "category": "系统工具"})
        self.assertEqual(self.service.categorize({"id": uninstaller["id"], "category": None}),
                         {"category": "卸载程序", "manual": False})

    def test_icon_loading_persists_cache_and_keeps_legacy_schema_compatible(self):
        fake_png = "data:image/png;base64,iVBORw0KGgo="
        exe = self.directory / "sample.exe"
        exe.touch()
        item = {**program("d", "示例程序", str(exe), ["desktop"]), "iconSource": str(exe)}
        with (patch.object(discovery, "local_drives", return_value={exe.anchor.casefold()}),
              patch.object(icons, "_extract_shell_icon", return_value=fake_png) as extract):
            self.refresh([item])
            first = self.service.query({})["items"][0]
            self.assertIsNone(first["icon"])
            self.assertTrue(first["iconPending"])

            loaded = self.service.icons({"ids": [item["id"], item["id"]]})
            self.assertEqual(loaded, {"icons": {item["id"]: fake_png}})
            self.assertEqual(extract.call_count, 1)

            # Cached immediately on subsequent queries and after reopening the catalog.
            second = self.service.query({})["items"][0]
            self.assertEqual(second["icon"], fake_png)
            self.assertFalse(second["iconPending"])
            reopened = ProgramIndex(self.directory)
            self.addCleanup(reopened.close)
            reopened_item = reopened.query({})["items"][0]
            self.assertEqual(reopened_item["icon"], fake_png)
            self.assertFalse(reopened_item["iconPending"])
            self.assertEqual(extract.call_count, 1)

        # Simulate a legacy 0.1.3 database without auxiliary icon tables.
        legacy_dir = self.directory / "legacy"
        legacy_dir.mkdir()
        with closing(sqlite3.connect(legacy_dir / "catalog.sqlite3")) as db, db:
            db.execute("CREATE TABLE snapshot (revision INTEGER, updated_at TEXT, item_count INTEGER NOT NULL, warnings TEXT NOT NULL)")
            db.execute("INSERT INTO snapshot VALUES (1, '2026-12-02T00:00:00+00:00', 1, '[]')")
            db.execute("CREATE TABLE roots (position INTEGER PRIMARY KEY, path TEXT NOT NULL)")
            db.execute("CREATE TABLE overrides (id TEXT PRIMARY KEY, category TEXT NOT NULL)")
            db.execute("""CREATE TABLE programs (
                id TEXT PRIMARY KEY, name TEXT NOT NULL, target TEXT NOT NULL, sources TEXT NOT NULL,
                auto_category TEXT NOT NULL, category TEXT NOT NULL, search_text TEXT NOT NULL
            )""")
            db.execute("INSERT INTO programs VALUES (?, '旧程序', ?, '[\"desktop\"]', '未分类', '未分类', '旧程序')",
                       ("e" * 64, str(exe)))
            db.execute("PRAGMA user_version = 1")
        legacy = ProgramIndex(legacy_dir)
        self.addCleanup(legacy.close)
        with (patch.object(discovery, "local_drives", return_value={exe.anchor.casefold()}),
              patch.object(icons, "_extract_shell_icon", return_value=fake_png)):
            row = legacy.query({})["items"][0]
            self.assertTrue(row["iconPending"])
            fallback = legacy.families({})["items"][0]
            self.assertEqual((fallback["id"], fallback["installationCount"], fallback["representative"]["versionLabel"]),
                             ("e" * 64, 1, ""))
            self.assertEqual(fallback["knownVersionCount"], 0)
            self.assertEqual(legacy.icons({"ids": ["e" * 64]}), {"icons": {"e" * 64: fake_png}})

    @unittest.skipUnless(os.name == "nt", "Windows shell icon extraction")
    def test_real_windows_icon_extraction_and_path_safety(self):
        # Reject unsafe icon sources before touching the shell.
        for bad in (r"\\server\share\app.exe", r"\\?\C:\Windows\notepad.exe", "shell:AppsFolder\\..\\evil", "bad/id"):
            key, candidates = icons.resolve_candidates(bad, bad, {"c:\\"})
            self.assertIsNone(key)
            self.assertEqual(candidates, [])

        notepad = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32" / "notepad.exe"
        if notepad.is_file():
            key, candidates = icons.resolve_candidates("", str(notepad))
            self.assertIsNotNone(key)
            with icons.IconSession() as session:
                data_url = session.extract(candidates)
            self.assertIsNotNone(data_url)
            self.assertTrue(data_url.startswith("data:image/png;base64,"))
            raw = base64.b64decode(data_url.split(",", 1)[1])
            self.assertTrue(raw.startswith(b"\x89PNG\r\n\x1a\n"))

    def test_incompatible_data_is_rejected_without_reset(self):
        with closing(sqlite3.connect(self.service.catalog.path)) as db:
            db.execute("PRAGMA user_version = 2")
        with self.assertRaisesRegex(ProtocolError, "格式不兼容"):
            ProgramIndex(self.directory)
        with closing(sqlite3.connect(self.service.catalog.path)) as db:
            self.assertEqual(db.execute("PRAGMA user_version").fetchone()[0], 2)
