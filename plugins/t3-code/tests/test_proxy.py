"""End-to-end loopback tests for T3 Code auth exchange, origin fence, SSE, WebSocket, and theme bridge."""
from __future__ import annotations

import asyncio
import json
import socket
import threading
import unittest
import urllib.error
import urllib.request

from t3_code.proxy import ReverseProxyServer


class MockT3Server:
    """Minimal asyncio server mimicking T3 Code server auth, origin fence, SSE, and /ws WebSocket."""

    def __init__(self, expected_token: str = "t3-pair-secret-123", *, legacy_bootstrap: bool = False):
        self.expected_token = expected_token
        self.legacy_bootstrap = legacy_bootstrap
        self.cookie_name = "t3_session"
        self.cookie_value = "signed-t3-session-xyz"
        self.port = 0
        self._loop: asyncio.AbstractEventLoop | None = None
        self._server: asyncio.AbstractServer | None = None
        self._ready = threading.Event()
        self._thread = threading.Thread(target=self._run, daemon=True)

    def start(self) -> int:
        self._thread.start()
        self._ready.wait(timeout=5.0)
        return self.port

    def stop(self) -> None:
        if self._loop and not self._loop.is_closed():
            fut = asyncio.run_coroutine_threadsafe(self._shutdown(), self._loop)
            try:
                fut.result(timeout=3.0)
            except Exception:
                pass
            if not self._loop.is_closed():
                try:
                    self._loop.call_soon_threadsafe(self._loop.stop)
                except RuntimeError:
                    pass
        self._thread.join(timeout=3.0)

    def _run(self) -> None:
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)
        self._loop = loop
        try:
            loop.run_until_complete(self._bind())
            self._ready.set()
            loop.run_forever()
        finally:
            pending = asyncio.all_tasks(loop)
            for task in pending:
                task.cancel()
            if pending:
                loop.run_until_complete(asyncio.gather(*pending, return_exceptions=True))
            loop.close()

    async def _bind(self) -> None:
        self._server = await asyncio.start_server(self._handle, "127.0.0.1", 0)
        self.port = self._server.sockets[0].getsockname()[1]

    async def _shutdown(self) -> None:
        if self._server:
            self._server.close()
            await self._server.wait_closed()
            self._server = None

    async def _handle(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        try:
            try:
                raw = await reader.readuntil(b"\r\n\r\n")
            except (asyncio.IncompleteReadError, ConnectionError, OSError):
                return
            lines = raw[:-4].decode("iso-8859-1").split("\r\n")
            method, target, _ver = lines[0].split(" ")
            headers: dict[str, str] = {}
            for line in lines[1:]:
                if ":" in line:
                    k, v = line.split(":", 1)
                    headers[k.strip().lower()] = v.strip()

            expected_host = f"127.0.0.1:{self.port}"
            if headers.get("host") != expected_host:
                writer.write(b"HTTP/1.1 403 Forbidden\r\nContent-Length: 9\r\nConnection: close\r\n\r\nBad Fence")
                await writer.drain()
                return

            body_bytes = b""
            cl = int(headers.get("content-length", "0") or "0")
            if cl > 0:
                body_bytes = await reader.readexactly(cl)

            auth_path = "/api/auth/bootstrap" if self.legacy_bootstrap else "/api/auth/browser-session"
            if method.upper() == "POST" and target in ("/api/auth/browser-session", "/api/auth/bootstrap"):
                if target != auth_path:
                    writer.write(b"HTTP/1.1 404 Not Found\r\nContent-Length: 9\r\nConnection: close\r\n\r\nNot Found")
                    await writer.drain()
                    return
                payload = json.loads(body_bytes.decode("utf-8"))
                if payload.get("credential") != self.expected_token:
                    writer.write(b"HTTP/1.1 401 Unauthorized\r\nContent-Length: 12\r\nConnection: close\r\n\r\nUnauthorized")
                    await writer.drain()
                    return
                resp_json = json.dumps({"authenticated": True, "sessionMethod": "browser-session-cookie"}).encode("utf-8")
                resp = (
                    "HTTP/1.1 200 OK\r\n"
                    "Content-Type: application/json\r\n"
                    f"Set-Cookie: {self.cookie_name}={self.cookie_value}; Path=/; HttpOnly; SameSite=Lax\r\n"
                    f"Content-Length: {len(resp_json)}\r\n"
                    "Connection: close\r\n\r\n"
                ).encode("iso-8859-1") + resp_json
                writer.write(resp)
                await writer.drain()
                return

            authed = f"{self.cookie_name}={self.cookie_value}" in headers.get("cookie", "")
            origin = headers.get("origin")
            if origin and origin != f"http://{expected_host}":
                writer.write(b"HTTP/1.1 403 Forbidden\r\nContent-Length: 10\r\nConnection: close\r\n\r\nBad Origin")
                await writer.drain()
                return

            if target == "/api/auth/session":
                resp_json = json.dumps({"authenticated": authed}).encode("utf-8")
                resp = (
                    "HTTP/1.1 200 OK\r\n"
                    "Content-Type: application/json\r\n"
                    f"Content-Length: {len(resp_json)}\r\n"
                    "Connection: close\r\n\r\n"
                ).encode("iso-8859-1") + resp_json
                writer.write(resp)
                await writer.drain()
                return

            if not authed:
                writer.write(b"HTTP/1.1 401 Unauthorized\r\nContent-Length: 12\r\nConnection: close\r\n\r\nUnauthorized")
                await writer.drain()
                return

            if target.startswith("/ws") and headers.get("upgrade", "").lower() == "websocket":
                resp = (
                    "HTTP/1.1 101 Switching Protocols\r\n"
                    "Upgrade: websocket\r\n"
                    "Connection: Upgrade\r\n"
                    "Sec-WebSocket-Accept: mock-accept\r\n\r\n"
                ).encode("iso-8859-1")
                writer.write(resp)
                await writer.drain()
                while True:
                    chunk = await reader.read(1024)
                    if not chunk:
                        break
                    writer.write(b"ECHO:" + chunk)
                    await writer.drain()
                return

            if target == "/" and method.upper() == "GET":
                page = b"<!doctype html><html><head><title>T3 Code</title></head><body><div id='root'></div></body></html>"
                resp = (
                    "HTTP/1.1 200 OK\r\n"
                    "Content-Type: text/html; charset=utf-8\r\n"
                    "X-Frame-Options: DENY\r\n"
                    "Content-Security-Policy: frame-ancestors 'none'\r\n"
                    f"Content-Length: {len(page)}\r\n"
                    "Connection: close\r\n\r\n"
                ).encode("iso-8859-1") + page
                writer.write(resp)
                await writer.drain()
                return

            payload = json.dumps({
                "method": method,
                "target": target,
                "origin": headers.get("origin", ""),
                "secFetchSite": headers.get("sec-fetch-site", ""),
                "body": body_bytes.decode("utf-8", errors="replace"),
            }).encode("utf-8")
            resp = (
                "HTTP/1.1 200 OK\r\n"
                "Content-Type: application/json\r\n"
                "X-Frame-Options: DENY\r\n"
                "Cross-Origin-Opener-Policy: same-origin\r\n"
                f"Content-Length: {len(payload)}\r\n"
                "Connection: close\r\n\r\n"
            ).encode("iso-8859-1") + payload
            writer.write(resp)
            await writer.drain()
        finally:
            writer.close()
            try:
                await writer.wait_closed()
            except OSError:
                pass


class ProxyTests(unittest.TestCase):
    def test_browser_session_exchange_origin_rewrite_ws_and_theme_injection(self):
        upstream = MockT3Server()
        up_port = upstream.start()
        proxy = ReverseProxyServer()
        proxy_url = proxy.start()
        try:
            with self.assertRaises(urllib.error.HTTPError) as ctx503:
                urllib.request.urlopen(proxy_url, timeout=5)
            self.assertEqual(ctx503.exception.code, 503)

            cookies, authed = proxy.exchange_pairing_token(up_port, upstream.expected_token)
            self.assertTrue(authed)
            self.assertEqual(cookies.get("t3_session"), upstream.cookie_value)
            self.assertTrue(proxy.check_session_authenticated(up_port, cookies))
            proxy.set_upstream(up_port, pairing_token=upstream.expected_token, cookies=cookies)

            req = urllib.request.Request(
                f"{proxy.origin}/api/orchestration/dispatch",
                data=b'{"kind":"ping"}',
                headers={
                    "Content-Type": "application/json",
                    "Origin": proxy.origin,
                    "Sec-Fetch-Site": "cross-site",
                },
                method="POST",
            )
            with urllib.request.urlopen(req, timeout=5) as resp:
                self.assertEqual(resp.status, 200)
                self.assertIsNone(resp.headers.get("X-Frame-Options"))
                self.assertIsNone(resp.headers.get("Cross-Origin-Opener-Policy"))
                body = json.loads(resp.read().decode("utf-8"))
                self.assertEqual(body["origin"], f"http://127.0.0.1:{up_port}")
                self.assertEqual(body["secFetchSite"], "same-origin")
                self.assertEqual(body["body"], '{"kind":"ping"}')

            # Full-duplex WebSocket upgrade (/ws)
            with socket.create_connection(("127.0.0.1", proxy.port), timeout=5) as sock:
                handshake = (
                    "GET /ws?protocol=1 HTTP/1.1\r\n"
                    f"Host: 127.0.0.1:{proxy.port}\r\n"
                    f"Origin: {proxy.origin}\r\n"
                    "Upgrade: websocket\r\n"
                    "Connection: Upgrade\r\n"
                    "Sec-WebSocket-Key: dGhlIHNhbXBsZSBub25jZQ==\r\n"
                    "Sec-WebSocket-Version: 13\r\n\r\n"
                ).encode("iso-8859-1")
                sock.sendall(handshake)
                reply = sock.recv(4096)
                self.assertIn(b"101 Switching Protocols", reply)
                sock.sendall(b"t3-ws-frame")
                self.assertEqual(sock.recv(4096), b"ECHO:t3-ws-frame")

            proxy.set_theme("sakura", True, True)
            with urllib.request.urlopen(f"{proxy.origin}/", timeout=5) as root_resp:
                self.assertIsNone(root_resp.headers.get("X-Frame-Options"))
                self.assertIsNone(root_resp.headers.get("Content-Security-Policy"))
                html_text = root_resp.read().decode("utf-8")
                self.assertIn('<script src="/__mokudesk_theme.js"></script></head>', html_text)

            with urllib.request.urlopen(f"{proxy.origin}/__mokudesk_theme.js", timeout=5) as js_resp:
                js_text = js_resp.read().decode("utf-8")
                self.assertIn('"palette": "sakura"', js_text)
                self.assertIn('"frosted": true', js_text)
                self.assertIn("--app-theme-canvas", js_text)
                self.assertIn("--contrast-foreground", js_text)
                self.assertIn("[data-app-sidebar]", js_text)
                self.assertIn("html[data-theme-id]", js_text)
                self.assertIn("mokudesk-t3-sweep", js_text)

            # Host spoofing rejected
            with socket.create_connection(("127.0.0.1", proxy.port), timeout=5) as sock:
                sock.sendall(b"GET / HTTP/1.1\r\nHost: evil.example\r\nConnection: close\r\n\r\n")
                self.assertTrue(sock.recv(1024).startswith(b"HTTP/1.1 403"))
        finally:
            proxy.stop()
            upstream.stop()

    def test_fallback_to_legacy_bootstrap_endpoint(self):
        upstream = MockT3Server(expected_token="legacy-secret", legacy_bootstrap=True)
        up_port = upstream.start()
        proxy = ReverseProxyServer()
        proxy.start()
        try:
            cookies, authed = proxy.exchange_pairing_token(up_port, "legacy-secret")
            self.assertTrue(authed)
            self.assertEqual(cookies.get("t3_session"), upstream.cookie_value)
        finally:
            proxy.stop()
            upstream.stop()


if __name__ == "__main__":
    unittest.main()
