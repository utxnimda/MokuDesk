"""Private loopback status/activation for one independently owned Web App desktop instance."""
from __future__ import annotations

from http.client import HTTPConnection, HTTPException
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import secrets
import tempfile
import threading
from typing import Callable

RECORD_NAME = ".desktop-instance.json"
MAX_RECORD = 4096


def read_desktop_state(data_dir: Path, *, activate: bool = False) -> dict | None:
    """Authenticate a live, matching independent desktop instance before reporting it."""
    path = data_dir / RECORD_NAME
    try:
        if path.stat().st_size > MAX_RECORD:
            raise ValueError("oversized record")
        record = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return None
    except (OSError, ValueError) as error:
        raise RuntimeError("DESKTOP_STATE_INVALID: 独立窗口状态文件无法读取；请检查本机数据目录。") from error
    if (
        not isinstance(record, dict)
        or record.get("schemaVersion") != 1
        or type(record.get("port")) is not int
        or not 1 <= record["port"] <= 65535
        or type(record.get("pid")) is not int
        or record["pid"] < 1
        or not all(
            isinstance(record.get(key), str)
            and len(record[key]) == 64
            and all(c in "0123456789abcdef" for c in record[key])
            for key in ("token", "instanceId")
        )
    ):
        raise RuntimeError("DESKTOP_STATE_INVALID: 独立窗口状态文件格式无效。")
    connection = HTTPConnection("127.0.0.1", record["port"], timeout=1.0)
    try:
        connection.request(
            "POST" if activate else "GET",
            "/activate" if activate else "/status",
            headers={"Authorization": "Bearer " + record["token"], "Connection": "close"},
        )
        response = connection.getresponse()
        if response.status != 200:
            return None
        raw = response.read(MAX_RECORD + 1)
        if len(raw) > MAX_RECORD:
            return None
        state = json.loads(raw)
        if (
            not isinstance(state, dict)
            or state.get("instanceId") != record["instanceId"]
            or state.get("pid") != record["pid"]
            or type(state.get("ready")) is not bool
        ):
            return None
        return {
            "running": True,
            "ready": state["ready"],
            "pid": state["pid"],
            "state": state.get("state", "starting"),
            "error": state.get("error"),
        }
    except (OSError, HTTPException, ValueError):
        return None
    finally:
        connection.close()


class DesktopControl:
    """Only status and window activation; no shell, file, config or stop commands."""

    def __init__(self, data_dir: Path, state: Callable[[], dict], activate: Callable[[], None]):
        self.path = data_dir / RECORD_NAME
        self.instance_id = secrets.token_hex(32)
        self.token = secrets.token_hex(32)
        self.ready = threading.Event()
        self._state = state
        self._activate = activate
        owner = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *_args):
                pass

            def do_GET(self):
                self.handle_request(False)

            def do_POST(self):
                self.handle_request(True)

            def handle_request(self, activating: bool):
                self.connection.settimeout(2.0)
                if (
                    self.headers.get("Host") != f"127.0.0.1:{owner.server.server_port}"
                    or self.headers.get("Origin") is not None
                    or not secrets.compare_digest(self.headers.get("Authorization", ""), "Bearer " + owner.token)
                ):
                    self.send_error(403)
                    return
                if self.path != ("/activate" if activating else "/status"):
                    self.send_error(404)
                    return
                if self.headers.get("Content-Length", "0") != "0" or self.headers.get("Transfer-Encoding"):
                    self.send_error(400)
                    return
                if activating:
                    owner._activate()
                snapshot = owner._state()
                payload = json.dumps(
                    {
                        "instanceId": owner.instance_id,
                        "pid": os.getpid(),
                        "ready": owner.ready.is_set(),
                        "state": snapshot.get("state", "starting"),
                        "error": snapshot.get("error"),
                    },
                    ensure_ascii=False,
                ).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self.send_header("Cache-Control", "no-store")
                self.send_header("Content-Length", str(len(payload)))
                self.send_header("Connection", "close")
                self.end_headers()
                self.wfile.write(payload)

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.server.daemon_threads = True
        self.thread = threading.Thread(target=self.server.serve_forever, kwargs={"poll_interval": 0.1}, daemon=True)

    def start(self) -> None:
        record = {
            "schemaVersion": 1,
            "instanceId": self.instance_id,
            "token": self.token,
            "port": self.server.server_port,
            "pid": os.getpid(),
        }
        descriptor, temporary = tempfile.mkstemp(prefix=".desktop-", dir=self.path.parent)
        try:
            with os.fdopen(descriptor, "w", encoding="utf-8") as stream:
                json.dump(record, stream)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temporary, self.path)
            self.thread.start()
        finally:
            if os.path.exists(temporary):
                os.unlink(temporary)

    def close(self) -> None:
        self.ready.clear()
        if self.thread.is_alive():
            self.server.shutdown()
            self.thread.join(timeout=3)
        self.server.server_close()
        try:
            record = json.loads(self.path.read_text(encoding="utf-8"))
            if record.get("instanceId") == self.instance_id:
                self.path.unlink()
        except FileNotFoundError:
            pass
