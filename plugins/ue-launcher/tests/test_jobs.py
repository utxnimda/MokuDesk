import os
import socket
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))

from ue_launcher import jobs, processes, receipts, recipes


def wait_for(condition):
    end = time.monotonic() + 8
    while not condition():
        if time.monotonic() > end:
            raise AssertionError("timed out waiting for job")
        time.sleep(.02)


class JobTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.jobs = jobs.Jobs(self.root / "data")
        self.project, self.target = self.workspace("branch A")

    def workspace(self, branch, name="Sample"):
        base = self.root / branch
        engine = base / "Engine"
        folder = base / "Project"
        folder.mkdir(parents=True)
        project = folder / (name + ".uproject")
        project.write_text('{"FileVersion":3}')
        for tool in ("AutomationTool", "UnrealBuildTool"):
            d = engine / "Binaries/DotNET" / tool
            d.mkdir(parents=True)
            (d / (tool + ".exe")).touch()
            (d / (tool + ".dll")).touch()
        binary = engine / "Binaries/Win64"
        binary.mkdir(parents=True)
        (binary / "UnrealEditor.exe").touch()
        return ({"id": branch, "name": name, "path": str(project), "engineRoot": str(engine),
                 "buildTargets": {"editor": name + "Editor", "client": name, "server": name + "Server"},
                 "targetRules": {"Game": [name], "Server": [name + "Server"], "Editor": [name + "Editor"]}},
                {"kind": "client", "id": "client", "targetName": name, "label": "游戏", "platform": "Win64",
                 "root": str(folder), "runnable": False, "executable": "", "configuration": "Development"})

    def status(self, job):
        return next(row["status"] for row in self.jobs.list() if row["id"] == job["id"])

    def test_parallel_spares_room_for_other_branches_and_can_cancel_conflict(self):
        other, target = self.workspace("branch B")
        held = threading.Event()
        with patch.object(self.jobs, "_build", side_effect=lambda *_: held.wait(5)):
            first = self.jobs.start(self.project, self.target, "build", {})
            queued = self.jobs.start(self.project, self.target, "build", {})
            second = self.jobs.start(other, target, "build", {})
            self.assertEqual([self.status(i) for i in [first, queued, second]], ["running", "queued", "running"])
            self.assertEqual(self.jobs.cancel(queued["id"])["status"], "cancelled")
            held.set()
            wait_for(lambda: self.status(first) == self.status(second) == "succeeded")

    def test_shared_engine_and_limit_one_serialize_otherwise_separate_projects(self):
        other, target = self.workspace("B")
        for same in (False, True):
            self.jobs.set_limit(2 if same else 1)
            if same:
                other["engineRoot"] = self.project["engineRoot"]
            held = threading.Event()
            with patch.object(self.jobs, "_build", side_effect=lambda *_: held.wait(5)):
                a = self.jobs.start(self.project, self.target, "build", {})
                b = self.jobs.start(other, target, "build", {})
                self.assertEqual(self.status(b), "queued")
                held.set()
                wait_for(lambda: self.status(a) == self.status(b) == "succeeded")

    def test_shutdown_waits_for_cancellation_and_rejects_new_work(self):
        entered, release = threading.Event(), threading.Event()

        def build(job, *_):
            entered.set()
            release.wait(4)
            if job["cancel"].is_set():
                raise processes.Cancelled()

        with patch.object(self.jobs, "_build", side_effect=build):
            a = self.jobs.start(self.project, self.target, "build", {})
            self.assertTrue(entered.wait(2))
            self.assertFalse(self.jobs.prepare_shutdown()["ready"])
            self.assertEqual(self.status(a), "cancelling")
            with self.assertRaises(ValueError):
                self.jobs.start(self.project, self.target, "build", {})
            release.set()
            wait_for(lambda: self.status(a) == "cancelled")
            self.assertTrue(self.jobs.prepare_shutdown()["ready"])

    def test_trustworthy_entry_and_preset_constraints(self):
        for preset in ({"map": "-ExecCmds=quit"}, {"extra": ["-ExecCmds=quit"]}, {"configuration": "Custom"},
                       {"map": "A", "address": "host"}, {"port": True}, {"address": "host ; echo"},
                       {"extra": "abc"}, {"width": 0}, {"address": "127.0.0.1:9000"}):
            with self.subTest(preset=preset), self.assertRaises(ValueError):
                jobs.normalize_preset(preset)
        options = jobs.normalize_preset({"address": "::1", "port": 7777, "windowed": True,
                                         "extra": ["-nosound"], "width": 1280})
        target = dict(self.target, kind="editor", runnable=True,
                      executable=str(Path(self.project["engineRoot"]) / "Binaries/Win64/UnrealEditor.exe"))
        _, args, _ = recipes.launch_command(self.project, target, options)
        self.assertEqual(args, [self.project["path"], "-game", "[::1]:7777", "-windowed", "-ResX=1280", "-nosound"])
        with self.assertRaises(ValueError):
            recipes.launch_command(self.project, dict(target, executable=sys.executable), {})

    def test_generic_recipes_and_separate_stage(self):
        project, target = self.workspace("src & env", "SampleGame")
        output = self.root / "some & archive" / "archive"
        cmd, _, _, post, config = recipes.build_recipe(project, target, {"configuration": "Test"}, output)
        self.assertIn("-pak", cmd)
        self.assertIn("-clientconfig=Test", cmd)
        self.assertIn(f"-stagingdirectory={output.parent / 'stage'}", cmd)
        self.assertIsNone(post)
        self.assertEqual(recipes.pre_steps(project, target, config, cmd), [])
        cmd, _, _, post, _ = recipes.build_recipe(project, dict(target, kind="server", targetName="SampleGameServer"),
                                                   {"configuration": "Test"}, output)
        self.assertIn("-server", cmd)
        self.assertIn("-noclient", cmd)
        self.assertIn("-pak", cmd)
        self.assertIsNone(post)
        self.assertEqual(recipes.build_configurations(project, "server"), ["Development", "DebugGame", "Test", "Shipping"])
        self.assertEqual(recipes.build_configurations(project, "editor"), ["Development", "DebugGame"])

    def test_failed_build_does_not_publish_or_replace_previous_build(self):
        old = self.jobs.archive_root(self.project) / "old" / "game.exe"
        old.parent.mkdir(parents=True)
        old.write_bytes(b"previous")
        with patch.object(jobs, "run_build"), patch.object(jobs.catalog, "list_targets", return_value=[]):
            task = self.jobs.start(self.project, self.target, "build", {})
            wait_for(lambda: self.status(task) == "failed")
        self.assertEqual(old.read_bytes(), b"previous")
        self.assertEqual(list(old.parents[1].iterdir()), [old.parent])

    def test_successful_build_publishes_unique_archive_and_starts_new_entry(self):
        launches = []

        def fake_products(_project, roots, **_):
            root = Path(roots[0]) / "Windows"
            root.mkdir(parents=True)
            exe = root / "Sample.exe"
            exe.touch()
            return [dict(self.target, executable=str(exe), root=str(root), runnable=True)]

        with patch.object(jobs, "run_build"), patch.object(jobs.catalog, "list_targets", side_effect=fake_products), \
             patch.object(jobs, "launch_interactive", side_effect=lambda exe, *_: launches.append(exe)):
            for _ in range(2):
                task = self.jobs.start(self.project, self.target, "buildLaunch", {})
                wait_for(lambda: self.status(task) == "succeeded")
        self.assertNotEqual(*launches)
        self.assertTrue(all(exe.exists() and exe.is_relative_to(self.jobs.archive_root(self.project)) for exe in launches))
        built = dict(self.target, executable=str(launches[-1]), runnable=True, root=str(launches[-1].parent))
        wait_for(lambda: self.jobs.freshness(self.project, built) == "current")
        # A changed cooked payload invalidates the whole archive, even when its entry is untouched.
        (launches[-1].parent / "changed.pak").write_bytes(b"modified")
        reopened = jobs.Jobs(self.root / "data")
        wait_for(lambda: reopened.freshness(self.project, built) == "stale")
        changed = Path(self.project["path"]).parent / "Content" / "map.uasset"
        changed.parent.mkdir()
        changed.write_bytes(b"modification")
        reloaded = jobs.Jobs(self.root / "data")
        wait_for(lambda: reloaded.freshness(self.project, built) == "stale")
        with patch.object(receipts, "input_stamp", side_effect=AssertionError("unexpected scan")):
            self.assertEqual(reloaded.freshness(self.project, self.target), "unknown")

    def test_ran_process_exit_and_cancel_entire_owned_tree(self):
        args = [sys.executable, "-c", "import sys; print('hello', flush=True); sys.exit(5)"]
        logged = []
        with self.assertRaisesRegex(RuntimeError, "5"):
            processes.run_build(args, self.root, dict(os.environ), threading.Event(), logged.append)
        self.assertIn("hello", logged)
        marker = self.root / "unwanted.txt"
        # Without tree cancellation, the grandchild survives and writes the marker.
        child = "import time, pathlib; time.sleep(1); pathlib.Path(" + repr(str(marker)) + ").touch()"
        script = "import subprocess, sys, time; subprocess.Popen([sys.executable, '-c', sys.argv[1]]); print('ready',flush=True); time.sleep(10)"
        stopped = threading.Event()
        with self.assertRaises(processes.Cancelled):
            processes.run_build([sys.executable, "-c", script, child], self.root, dict(os.environ), stopped,
                                lambda text: stopped.set() if "ready" in text else None)
        time.sleep(1.2)
        self.assertFalse(marker.exists())

    def test_server_launch_reserves_port_and_detects_external_udp_listener(self):
        exe = Path(self.project["path"]).parent / "SampleServer.exe"
        exe.touch()
        server = dict(self.target, kind="server", targetName="SampleServer", executable=str(exe), runnable=True)
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as external:
            external.bind(("127.0.0.1", 0))
            port = external.getsockname()[1]
            with patch.object(jobs, "launch_interactive") as launch:
                task = self.jobs.start(self.project, server, "launch", {"port": port})
                wait_for(lambda: self.status(task) == "failed")
                launch.assert_not_called()
        with patch.object(jobs, "launch_interactive") as launch:
            first = self.jobs.start(self.project, server, "launch", {"port": port})
            wait_for(lambda: self.status(first) == "succeeded")
            following = self.jobs.start(self.project, server, "launch", {"port": port})
            wait_for(lambda: self.status(following) == "failed")
            self.assertEqual(launch.call_count, 1)
            self.assertIn(f"-port={port}", launch.call_args.args[1])

    def test_active_editor_and_drifted_perforce_workspace_leave_build_untouched(self):
        with patch.object(jobs, "editor_running", return_value=True), patch.object(jobs, "run_build") as build:
            task = self.jobs.start(self.project, self.target, "build", {})
            wait_for(lambda: self.status(task) == "failed")
            build.assert_not_called()
        project = dict(self.project, p4Verified=True)
        with patch.object(jobs.p4, "assert_binding", side_effect=ValueError("stream changed")), \
                patch.object(jobs, "run_build") as build:
            task = self.jobs.start(project, self.target, "build", {})
            wait_for(lambda: self.status(task) == "failed")
            build.assert_not_called()

    def test_sibling_descriptors_share_one_project_write_lock(self):
        other, target = self.workspace("other")
        other["path"] = str(Path(self.project["path"]).with_name("Sibling.uproject"))
        held = threading.Event()
        with patch.object(self.jobs, "_build", side_effect=lambda *_: held.wait(5)):
            a = self.jobs.start(self.project, self.target, "build", {})
            b = self.jobs.start(other, target, "build", {})
            self.assertEqual(self.status(b), "queued")
            held.set()
            wait_for(lambda: self.status(a) == self.status(b) == "succeeded")

    @unittest.skipUnless(os.name == "nt" and os.environ.get("OPENDESK_UE_DESKTOP_SMOKE") == "1",
                         "requires an interactive Windows desktop")
    def test_desktop_launch_outlives_callers_job(self):
        # Use a synthetic GUI-subsystem interpreter; this smoke never launches a real UE project.
        probe, marker = self.root / "probe.py", self.root / "observed.txt"
        probe.write_text("import sys,time; from pathlib import Path; time.sleep(2); "
                         "Path(sys.argv[1]).write_text(sys.argv[2])", encoding="ascii")
        pythonw = Path(sys._base_executable).with_name("pythonw.exe")
        label = "UE & parameters with spaces"
        worker = ("import sys; sys.path.insert(0,sys.argv[1]); from ue_launcher.processes import launch_interactive; "
                  "launch_interactive(sys.argv[2],sys.argv[3:-1],sys.argv[-1])")
        backend = Path(__file__).resolve().parents[1] / "backend"
        output = []
        processes.run_build([sys.executable, "-B", "-c", worker, str(backend), str(pythonw), "-I", "-B",
                             str(probe), str(marker), label, str(self.root)], self.root,
                            dict(os.environ, PYTHONIOENCODING="utf-8"), threading.Event(), output.append)
        wait_for(marker.is_file)
        self.assertEqual(marker.read_text(), label)
