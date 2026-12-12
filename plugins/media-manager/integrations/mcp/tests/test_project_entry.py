"""Round-trip UTF-8 over the exact stdio command configured for this project."""
import json
import os
from pathlib import Path
import subprocess
import tempfile
import tomllib
import unittest


PLUGIN = Path(__file__).resolve().parents[3]
PROJECT = PLUGIN.parents[1]


@unittest.skipUnless(os.name == "nt" and (PROJECT / ".venvs/media-manager/Scripts/python.exe").is_file(),
                     "Windows project launcher uses the local media-manager Python environment")
class ProjectEntryTest(unittest.TestCase):
    def test_project_and_plugin_directories(self):
        config = tomllib.loads((PROJECT / ".codex/config.toml").read_text(encoding="utf-8"))
        entry = config["mcp_servers"]["media-manager"]
        requests = [
            {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-06-18",
             "clientInfo": {"name": "项目入口验证", "version": "1"}, "capabilities": {}}},
            {"jsonrpc": "2.0", "method": "notifications/initialized"},
            {"jsonrpc": "2.0", "method": "tools/list", "id": "片名与人物校验"},
        ]
        wire = b"".join(json.dumps(q, ensure_ascii=False).encode("utf-8") + b"\n" for q in requests)
        with tempfile.TemporaryDirectory() as tmp:
            workspace = Path(tmp) / "临时作品资料"
            for folder in ("config", "data"):
                (workspace / folder).mkdir(parents=True)
            for cwd in (PROJECT, PLUGIN):
                with self.subTest(started_in=cwd.name):
                    run = subprocess.run([entry["command"], *entry["args"]], input=wire, capture_output=True,
                                         cwd=cwd, env=dict(os.environ, MEDIA_MANAGER_WORKSPACE_ROOT=str(workspace)),
                                         timeout=30, creationflags=subprocess.CREATE_NO_WINDOW)
                    self.assertEqual(run.returncode, 0, run.stderr.decode("utf-8", errors="replace"))
                    responses = [json.loads(line) for line in run.stdout.decode("utf-8").splitlines()]
                    self.assertEqual([r["id"] for r in responses], [1, "片名与人物校验"])
                    tools = {t["name"]: t for t in responses[1]["result"]["tools"]}
                    self.assertEqual(tools["find_work"]["annotations"]["title"], "查找本地作品")
                    self.assertIn("收集", tools["preview_add_collection"]["description"])


if __name__ == "__main__":
    unittest.main()
