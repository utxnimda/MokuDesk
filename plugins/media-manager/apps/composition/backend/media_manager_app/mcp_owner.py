"""Authenticated loopback channel to the process that owns the desktop workspace."""
from __future__ import annotations

import ctypes
import hashlib
import hmac
import json
import logging
import os
from pathlib import Path
import secrets
import select
import socket
import socketserver
import tempfile
import threading


def _endpoint_path(workspace):
    name = hashlib.sha256(os.fsencode(os.path.normcase(str(workspace.resolve())))).hexdigest()
    if os.name == "nt":
        local = Path(os.environ.get("LOCALAPPDATA", ""))
        if not local.is_absolute():
            raise OSError("缺少当前用户的本地应用数据目录")
    else:
        local = Path.home() / ".local/state"
    return local / "MokuDesk/media-manager/mcp" / (name + ".endpoint")


def _user_protect(raw, *, decrypt=False):
    # DPAPI uses the current Windows account. POSIX endpoint files are mode 0600.
    if os.name != "nt":
        return raw
    from ctypes import wintypes

    class Blob(ctypes.Structure):
        _fields_ = [("size", wintypes.DWORD), ("data", ctypes.c_void_p)]

    buffer = ctypes.create_string_buffer(raw)
    source = Blob(len(raw), ctypes.cast(buffer, ctypes.c_void_p))
    target = Blob()
    api = ctypes.WinDLL("crypt32", use_last_error=True)
    operation = api.CryptUnprotectData if decrypt else api.CryptProtectData
    if not operation(ctypes.byref(source), None, None, None, None, 1, ctypes.byref(target)):
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        return ctypes.string_at(target.data, target.size)
    finally:
        ctypes.windll.kernel32.LocalFree(ctypes.c_void_p(target.data))


def _send(stream, value, *, limit=262144):
    data = json.dumps(value, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode()
    if len(data) > limit:
        raise ValueError("工具消息过大，请缩小查询范围")
    stream.write(data + b"\n")
    stream.flush()


def _read(stream, limit):
    line = stream.readline(limit + 1)
    if not line:
        raise EOFError("作品管理器连接已关闭，请重新预览")
    if not line.endswith(b"\n") or len(line) > limit:
        raise ValueError("无效的工具帧长度")
    value = json.loads(line)
    if not isinstance(value, dict):
        raise ValueError("工具帧必须为对象")
    return value


def _proof(key, side, challenge):
    return hmac.new(key, (side + challenge).encode("ascii"), hashlib.sha256).hexdigest()


class _Server(socketserver.ThreadingTCPServer):
    # Each accepted client owns one ToolSession. Closing idle clients on shutdown
    # lets server_close join all handlers without interrupting accepted writes.
    allow_reuse_address = False

    def process_request(self, request, address):
        with self.owner.guard:
            if self.owner.draining or len(self.owner.clients) >= 16:
                self.shutdown_request(request)
                return
            self.owner.clients.add(request)
        super().process_request(request, address)

    def shutdown_request(self, request):
        with self.owner.guard:
            self.owner.clients.discard(request)
            self.owner.active.discard(request)
        super().shutdown_request(request)


class _Handler(socketserver.StreamRequestHandler):
    def handle(self):
        owner = self.server.owner
        try:
            self.request.settimeout(5)
            hello = _read(self.rfile, 256)
            client_nonce = hello.get("hello")
            if not isinstance(client_nonce, str) or len(bytes.fromhex(client_nonce)) != 32:
                return
            server_nonce = secrets.token_hex(32)
            challenge = client_nonce + server_nonce
            _send(self.wfile, {"nonce": server_nonce, "proof": _proof(owner.key, "server", challenge)})
            if not hmac.compare_digest(_read(self.rfile, 256).get("proof", ""), _proof(owner.key, "client", challenge)):
                return
            session = owner.new_session()
            _send(self.wfile, {"ready": True})
            while not owner.draining:
                # shutdown(SHUT_RDWR) alone does not reliably interrupt a blocking
                # recv in a different thread on Windows. Poll idle connections.
                if not select.select([self.request], [], [], .25)[0]:
                    continue
                request = _read(self.rfile, 16385)
                with owner.guard:
                    if owner.draining:
                        return
                    owner.active.add(self.request)
                try:
                    if set(request) != {"name", "arguments"}:
                        raise ValueError("未知工具请求")
                    result = session.call(request["name"], request["arguments"])
                    _send(self.wfile, {"result": result})
                except (ValueError, RuntimeError, KeyError) as exc:
                    _send(self.wfile, {"error": str(exc)[:1024]})
                finally:
                    with owner.guard:
                        owner.active.discard(self.request)
                        stopping = owner.draining
                if stopping:
                    return
        except (EOFError, OSError, ValueError, TypeError, RecursionError):
            # A broken connection may follow a committed operation. Never replay it.
            logging.getLogger(__name__).debug("Workspace tool client disconnected or rejected")


class WorkspaceToolOwner:
    def __init__(self, workspace, new_session):
        self.endpoint = _endpoint_path(Path(workspace))
        self.new_session = new_session
        self.key = secrets.token_bytes(32)
        self.guard = threading.RLock()
        self.draining = False
        self.clients = set()
        self.active = set()
        self.server = None
        self.thread = None

    def start(self):
        server = _Server(("127.0.0.1", 0), _Handler)
        server.owner = self
        try:
            payload = json.dumps({"version": 1, "port": server.server_address[1], "key": self.key.hex()}).encode()
            protected = _user_protect(payload)
            self.endpoint.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            with tempfile.NamedTemporaryFile(dir=self.endpoint.parent, delete=False) as file:
                tmp = Path(file.name)
                try:
                    file.write(protected)
                    file.close()
                    os.replace(tmp, self.endpoint)
                finally:
                    tmp.unlink(missing_ok=True)
            self.server = server
            self.thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": .1},
                                           name="media-mcp-owner", daemon=True)
            self.thread.start()
        except BaseException:
            server.server_close()
            raise

    @property
    def busy(self):
        with self.guard:
            return bool(self.active)

    def begin_shutdown(self):
        with self.guard:
            self.draining = True
            idle = self.clients - self.active
            for conn in idle:
                try:
                    conn.shutdown(socket.SHUT_RDWR)
                except OSError:
                    # A peer may have finished disconnecting before its handler returns.
                    logging.getLogger(__name__).debug("Workspace tool socket already closed")

    def stop(self):
        self.begin_shutdown()
        if self.server is not None:
            self.server.shutdown()
            self.server.server_close()
            self.thread.join()
            self.server = None
            self.endpoint.unlink(missing_ok=True)


class WorkspaceToolClient:
    def __init__(self, workspace):
        endpoint = _endpoint_path(Path(workspace))
        with endpoint.open("rb") as file:
            payload = file.read(8193)
        if len(payload) > 8192:
            raise ValueError("无效的工作区连接信息")
        meta = json.loads(_user_protect(payload, decrypt=True))
        if meta.get("version") != 1 or type(meta.get("port")) is not int or not 1 <= meta["port"] <= 65535:
            raise ValueError("工作区工具连接版本或端口无效")
        key = bytes.fromhex(meta["key"])
        if len(key) != 32:
            raise ValueError("工作区工具凭据无效")
        self.socket = socket.create_connection(("127.0.0.1", meta["port"]), timeout=5)
        self.stream = self.socket.makefile("rwb")
        try:
            nonce = secrets.token_hex(32)
            _send(self.stream, {"hello": nonce})
            reply = _read(self.stream, 512)
            challenge = nonce + reply["nonce"]
            if not hmac.compare_digest(reply["proof"], _proof(key, "server", challenge)):
                raise ValueError("作品管理器身份校验失败")
            _send(self.stream, {"proof": _proof(key, "client", challenge)})
            if _read(self.stream, 128) != {"ready": True}:
                raise ValueError("工作区不接受工具调用")
            # The stdio worker returns a pollable job while an operation is
            # running. A fixed read deadline could orphan a legitimate copy.
            self.socket.settimeout(None)
        except BaseException:
            self.close()
            raise

    def call(self, name, arguments):
        _send(self.stream, {"name": name, "arguments": arguments}, limit=16384)
        reply = _read(self.stream, 262145)
        if "error" in reply:
            raise ValueError(reply["error"])
        return reply["result"]

    def close(self):
        try:
            self.stream.close()
        finally:
            self.socket.close()
