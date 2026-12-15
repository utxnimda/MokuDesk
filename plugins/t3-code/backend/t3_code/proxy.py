"""Pure-stdlib asyncio HTTP/1.1 + WebSocket streaming reverse proxy for T3 Code.

Responsibilities:
- Listens strictly on 127.0.0.1:<os-port> with Host header verification.
- Exchanges T3 Code's one-time startup/pairing credential server-side via
  POST /api/auth/browser-session (with fallback to POST /api/auth/bootstrap)
  for its HttpOnly `t3_session` cookie so secrets never enter the browser URL
  and WebView2 iframe cookie restrictions cannot break authentication.
- Rewrites Host, Origin, Referer, and Sec-Fetch-Site to 127.0.0.1:<upstream_port>
  to satisfy T3 Code's EnvironmentAuth origin fence for HTTP and /ws upgrades.
- Strips X-Frame-Options / CSP / COOP / COEP headers so MokuDesk's Web App iframe
  can embed the full T3 Code UI, preview tabs, and integrated terminals.
- Streams HTTP bodies and splices WebSocket connections full-duplex.
"""
from __future__ import annotations

import asyncio
from dataclasses import dataclass
from http.cookies import SimpleCookie
import html
import json
import threading
from typing import Callable

from .theme_bridge import (
    THEME_API_PATH,
    THEME_BRIDGE_PATH,
    build_theme_bridge_js,
    inject_theme_script,
    normalize_theme_spec,
)

MAX_HEADER_BYTES = 64 * 1024
MAX_HTML_INJECT_BYTES = 512 * 1024
STREAM_CHUNK = 16 * 1024
STRIP_RESPONSE_HEADERS = frozenset({
    "x-frame-options",
    "content-security-policy",
    "content-security-policy-report-only",
    "cross-origin-opener-policy",
    "cross-origin-embedder-policy",
    "cross-origin-resource-policy",
})


@dataclass
class UpstreamTarget:
    port: int
    pairing_token: str = ""
    cookies: dict[str, str] | None = None


def _parse_headers(raw_block: bytes) -> tuple[str, list[tuple[str, str]]]:
    text = raw_block.decode("iso-8859-1")
    lines = text.split("\r\n")
    first_line = lines[0]
    headers: list[tuple[str, str]] = []
    for line in lines[1:]:
        if not line:
            continue
        if ":" not in line:
            raise ValueError("Malformed HTTP header")
        name, value = line.split(":", 1)
        headers.append((name.strip(), value.strip()))
    return first_line, headers


def _extract_set_cookie_pairs(value: str) -> dict[str, str]:
    jar = SimpleCookie()
    try:
        jar.load(value)
    except Exception:
        first = value.split(";", 1)[0]
        if "=" in first:
            k, v = first.split("=", 1)
            k = k.strip()
            if k:
                return {k: v.strip()}
        return {}
    return {k: morsel.value for k, morsel in jar.items()}


def _relax_set_cookie_for_loopback(value: str) -> str:
    parts = [part.strip() for part in value.split(";")]
    rewritten: list[str] = []
    for idx, part in enumerate(parts):
        if idx == 0:
            rewritten.append(part)
            continue
        lower = part.lower()
        if lower == "secure":
            continue
        if lower.startswith("samesite="):
            rewritten.append("SameSite=Lax")
            continue
        rewritten.append(part)
    return "; ".join(rewritten)


def _merge_cookie_header(client_cookie: str, managed_cookies: dict[str, str]) -> str:
    merged: dict[str, str] = {}
    if client_cookie:
        for item in client_cookie.split(";"):
            item = item.strip()
            if "=" in item:
                k, v = item.split("=", 1)
                k = k.strip()
                if k:
                    merged[k] = v.strip()
    for k, v in managed_cookies.items():
        merged[k] = v
    return "; ".join(f"{k}={v}" for k, v in merged.items())


def _is_websocket_upgrade(headers: list[tuple[str, str]]) -> bool:
    has_upgrade_conn = False
    has_ws = False
    for name, value in headers:
        lower = name.lower()
        if lower == "connection" and "upgrade" in value.lower():
            has_upgrade_conn = True
        elif lower == "upgrade" and value.lower() == "websocket":
            has_ws = True
    return has_upgrade_conn and has_ws


def _is_html_navigation_path(target: str) -> bool:
    path = target.split("?", 1)[0]
    if path in ("/", "/index.html", "/pair"):
        return True
    if path.startswith("/api/") or path.startswith("/oauth/") or path.startswith("/assets/") or path.startswith("/ws"):
        return False
    # SPA routes have no file extension in the final segment.
    last_segment = path.rsplit("/", 1)[-1]
    return "." not in last_segment


async def _read_http_head(reader: asyncio.StreamReader) -> bytes:
    buf = bytearray()
    while True:
        chunk = await reader.readuntil(b"\r\n\r\n")
        buf.extend(chunk)
        if len(buf) > MAX_HEADER_BYTES:
            raise ValueError("HTTP header block too large")
        return bytes(buf)


async def _forward_chunked_body(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
    while True:
        size_line = await reader.readline()
        if not size_line:
            return
        writer.write(size_line)
        size_token = size_line.split(b";", 1)[0].strip()
        size = int(size_token, 16)
        if size == 0:
            while True:
                trailer = await reader.readline()
                writer.write(trailer)
                if trailer in (b"\r\n", b"\n", b""):
                    break
            await writer.drain()
            return
        remaining = size + 2
        while remaining > 0:
            data = await reader.read(min(STREAM_CHUNK, remaining))
            if not data:
                await writer.drain()
                return
            writer.write(data)
            remaining -= len(data)
        await writer.drain()


async def _forward_exact_body(reader: asyncio.StreamReader, writer: asyncio.StreamWriter, length: int) -> None:
    remaining = length
    while remaining > 0:
        data = await reader.read(min(STREAM_CHUNK, remaining))
        if not data:
            break
        writer.write(data)
        await writer.drain()
        remaining -= len(data)


async def _pipe_stream(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
    try:
        while True:
            data = await reader.read(STREAM_CHUNK)
            if not data:
                break
            writer.write(data)
            await writer.drain()
    except (ConnectionError, OSError, asyncio.CancelledError):
        pass
    finally:
        try:
            if writer.can_write_eof():
                writer.write_eof()
        except (OSError, RuntimeError):
            pass


class ReverseProxyServer:
    """Thread-hosted asyncio reverse proxy bound to 127.0.0.1:<random-port>."""

    def __init__(
        self,
        log_callback: Callable[[str], None] | None = None,
        theme_update_handler: Callable[[dict], dict] | None = None,
        theme_context_provider: Callable[[], dict] | None = None,
    ):
        self._log = log_callback or (lambda _msg: None)
        self._theme_update_handler = theme_update_handler
        self._theme_context_provider = theme_context_provider
        self._lock = threading.RLock()
        self._upstream: UpstreamTarget | None = None
        self._status_message = "T3 Code 尚未启动。"
        self._port = 0
        self._loop: asyncio.AbstractEventLoop | None = None
        self._server: asyncio.AbstractServer | None = None
        self._thread: threading.Thread | None = None
        self._ready_event = threading.Event()
        self._start_error: BaseException | None = None
        self._tasks: set[asyncio.Task] = set()
        self._closing = False
        self._theme_palette = "native"
        self._theme_frosted = False
        self._theme_transparent_host = False

    def set_theme(self, palette: str, frosted: bool = False, transparent_host: bool = False) -> tuple[str, bool, bool]:
        clean_palette, clean_frosted, clean_transparent = normalize_theme_spec(palette, frosted, transparent_host)
        with self._lock:
            self._theme_palette = clean_palette
            self._theme_frosted = clean_frosted
            self._theme_transparent_host = clean_transparent
        return clean_palette, clean_frosted, clean_transparent

    def current_theme(self) -> tuple[str, bool, bool]:
        with self._lock:
            return self._theme_palette, self._theme_frosted, self._theme_transparent_host

    @property
    def port(self) -> int:
        return self._port

    @property
    def origin(self) -> str:
        return f"http://127.0.0.1:{self._port}" if self._port else ""

    def start(self) -> str:
        with self._lock:
            if self._thread and self._thread.is_alive() and self._port:
                return f"{self.origin}/"
            self._closing = False
            self._start_error = None
            self._ready_event.clear()
            self._thread = threading.Thread(target=self._run_loop, name="t3-reverse-proxy", daemon=True)
            self._thread.start()
        if not self._ready_event.wait(timeout=10.0):
            raise RuntimeError("PROXY_START_TIMEOUT: local reverse proxy did not bind in time.")
        if self._start_error is not None:
            raise RuntimeError(f"PROXY_START_FAILED: {self._start_error}") from self._start_error
        return f"{self.origin}/"

    def set_status_message(self, message: str) -> None:
        with self._lock:
            self._status_message = message

    def clear_upstream(self, message: str = "T3 Code 已停止。") -> None:
        with self._lock:
            self._upstream = None
            self._status_message = message

    def set_upstream(self, port: int, pairing_token: str = "", cookies: dict[str, str] | None = None) -> None:
        with self._lock:
            self._upstream = UpstreamTarget(
                port=port,
                pairing_token=pairing_token,
                cookies=dict(cookies or {}),
            )
            self._status_message = "T3 Code 运行中。"

    def current_cookies(self) -> dict[str, str]:
        with self._lock:
            if not self._upstream or not self._upstream.cookies:
                return {}
            return dict(self._upstream.cookies)

    def exchange_pairing_token(self, port: int, token: str, timeout: float = 8.0) -> tuple[dict[str, str], bool]:
        """Exchange a T3 Code one-time startup/pairing credential for a browser session cookie.

        Returns (cookies_dict, authenticated_flag).
        """
        if not token:
            return ({}, False)
        loop = self._loop
        if loop is None or loop.is_closed():
            return asyncio.run(self._exchange_pairing_token_async(port, token, timeout))
        future = asyncio.run_coroutine_threadsafe(self._exchange_pairing_token_async(port, token, timeout), loop)
        return future.result(timeout=timeout + 2.0)

    @staticmethod
    async def _read_small_json_body(
        reader: asyncio.StreamReader,
        resp_headers: list[tuple[str, str]],
        timeout: float,
    ) -> bytes:
        is_chunked = any(
            k.lower() == "transfer-encoding" and "chunked" in v.lower()
            for k, v in resp_headers
        )
        if is_chunked:
            buf = bytearray()
            while True:
                size_line = await asyncio.wait_for(reader.readline(), timeout=timeout)
                if not size_line:
                    break
                size = int(size_line.split(b";", 1)[0].strip(), 16)
                if size == 0:
                    break
                if len(buf) + size > 65536:
                    break
                buf.extend(await asyncio.wait_for(reader.readexactly(size), timeout=timeout))
                await asyncio.wait_for(reader.readexactly(2), timeout=timeout)
            return bytes(buf)
        for name, value in resp_headers:
            if name.lower() == "content-length":
                try:
                    length = max(0, min(65536, int(value.strip())))
                except ValueError:
                    break
                return await asyncio.wait_for(reader.readexactly(length), timeout=timeout) if length else b""
        return await asyncio.wait_for(reader.read(65536), timeout=timeout)

    async def _post_auth_endpoint(
        self,
        port: int,
        endpoint: str,
        token: str,
        timeout: float,
    ) -> tuple[int, dict[str, str], dict]:
        reader, writer = await asyncio.wait_for(asyncio.open_connection("127.0.0.1", port), timeout=timeout)
        try:
            body = json.dumps({"credential": token}, ensure_ascii=False).encode("utf-8")
            req = (
                f"POST {endpoint} HTTP/1.1\r\n"
                f"Host: 127.0.0.1:{port}\r\n"
                f"Origin: http://127.0.0.1:{port}\r\n"
                f"Content-Type: application/json\r\n"
                f"Content-Length: {len(body)}\r\n"
                f"Connection: close\r\n\r\n"
            ).encode("iso-8859-1") + body
            writer.write(req)
            await writer.drain()
            raw_head = await asyncio.wait_for(_read_http_head(reader), timeout=timeout)
            status_line, resp_headers = _parse_headers(raw_head[:-4])
            parts = status_line.split(" ", 2)
            code = int(parts[1]) if len(parts) >= 2 and parts[1].isdigit() else 500
            cookies: dict[str, str] = {}
            for name, value in resp_headers:
                if name.lower() == "set-cookie":
                    cookies.update(_extract_set_cookie_pairs(value))
            raw_body = await self._read_small_json_body(reader, resp_headers, timeout)
            parsed: dict = {}
            try:
                text = raw_body.decode("utf-8", errors="replace").strip()
                if text.startswith("{"):
                    obj = json.loads(text)
                    if isinstance(obj, dict):
                        parsed = obj
            except json.JSONDecodeError:
                pass
            return code, cookies, parsed
        finally:
            writer.close()
            try:
                await writer.wait_closed()
            except OSError:
                pass

    async def _exchange_pairing_token_async(
        self,
        port: int,
        token: str,
        timeout: float = 8.0,
    ) -> tuple[dict[str, str], bool]:
        # Current T3 Code servers use POST /api/auth/browser-session; earlier builds used /api/auth/bootstrap.
        for endpoint in ("/api/auth/browser-session", "/api/auth/bootstrap"):
            code, cookies, body = await self._post_auth_endpoint(port, endpoint, token, timeout)
            if code == 404:
                continue
            authenticated = (200 <= code < 300) and (bool(cookies) or body.get("authenticated") is True)
            if cookies or authenticated:
                return (cookies, authenticated)
            if 400 <= code < 500:
                return ({}, False)
        return ({}, False)

    def check_session_authenticated(self, port: int, cookies: dict[str, str] | None = None, timeout: float = 4.0) -> bool:
        """Query GET /api/auth/session against upstream to verify whether authentication is active."""
        loop = self._loop
        if loop is None or loop.is_closed():
            return asyncio.run(self._check_session_async(port, cookies or {}, timeout))
        future = asyncio.run_coroutine_threadsafe(self._check_session_async(port, cookies or {}, timeout), loop)
        return future.result(timeout=timeout + 2.0)

    async def _check_session_async(self, port: int, cookies: dict[str, str], timeout: float) -> bool:
        try:
            reader, writer = await asyncio.wait_for(asyncio.open_connection("127.0.0.1", port), timeout=timeout)
        except (OSError, asyncio.TimeoutError):
            return False
        try:
            cookie_line = ""
            if cookies:
                cookie_val = "; ".join(f"{k}={v}" for k, v in cookies.items())
                cookie_line = f"Cookie: {cookie_val}\r\n"
            req = (
                f"GET /api/auth/session HTTP/1.1\r\n"
                f"Host: 127.0.0.1:{port}\r\n"
                f"Origin: http://127.0.0.1:{port}\r\n"
                f"{cookie_line}"
                f"Connection: close\r\n\r\n"
            ).encode("iso-8859-1")
            writer.write(req)
            await writer.drain()
            raw_head = await asyncio.wait_for(_read_http_head(reader), timeout=timeout)
            status_line, resp_headers = _parse_headers(raw_head[:-4])
            parts = status_line.split(" ", 2)
            code = int(parts[1]) if len(parts) >= 2 and parts[1].isdigit() else 500
            if code != 200:
                return False
            raw_body = await self._read_small_json_body(reader, resp_headers, timeout)
            data = json.loads(raw_body.decode("utf-8", errors="replace"))
            return isinstance(data, dict) and data.get("authenticated") is True
        except Exception:
            return False
        finally:
            writer.close()
            try:
                await writer.wait_closed()
            except OSError:
                pass

    def stop(self) -> None:
        with self._lock:
            self._closing = True
            self._upstream = None
            loop = self._loop
            thread = self._thread
        if loop and not loop.is_closed():
            fut = asyncio.run_coroutine_threadsafe(self._shutdown_async(), loop)
            try:
                fut.result(timeout=5.0)
            except Exception:
                pass
            if not loop.is_closed():
                try:
                    loop.call_soon_threadsafe(loop.stop)
                except RuntimeError:
                    pass
        if thread and thread.is_alive():
            thread.join(timeout=5.0)

    def _run_loop(self) -> None:
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)
        self._loop = loop
        try:
            loop.run_until_complete(self._start_server())
            self._ready_event.set()
            loop.run_forever()
        except BaseException as error:
            self._start_error = error
            self._ready_event.set()
        finally:
            try:
                pending = asyncio.all_tasks(loop)
                for task in pending:
                    task.cancel()
                if pending:
                    loop.run_until_complete(asyncio.gather(*pending, return_exceptions=True))
            finally:
                loop.close()

    async def _start_server(self) -> None:
        server = await asyncio.start_server(self._handle_connection, host="127.0.0.1", port=0)
        sock = server.sockets[0]
        self._port = sock.getsockname()[1]
        self._server = server

    async def _shutdown_async(self) -> None:
        for task in list(self._tasks):
            task.cancel()
        if self._tasks:
            await asyncio.gather(*list(self._tasks), return_exceptions=True)
        if self._server is not None:
            self._server.close()
            try:
                await self._server.wait_closed()
            except OSError:
                pass
            self._server = None

    def _handle_connection(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        task = asyncio.create_task(self._serve_client(reader, writer))
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    async def _send_simple(
        self,
        writer: asyncio.StreamWriter,
        status: str,
        content_type: str,
        body: bytes,
    ) -> None:
        head = (
            f"HTTP/1.1 {status}\r\n"
            f"Content-Type: {content_type}\r\n"
            f"Content-Length: {len(body)}\r\n"
            f"Cache-Control: no-store\r\n"
            f"Connection: close\r\n\r\n"
        ).encode("iso-8859-1")
        writer.write(head + body)
        await writer.drain()

    async def _serve_client(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        upstream_writer: asyncio.StreamWriter | None = None
        try:
            try:
                raw_head = await asyncio.wait_for(_read_http_head(reader), timeout=15.0)
            except (asyncio.IncompleteReadError, asyncio.LimitOverrunError, asyncio.TimeoutError, ValueError, OSError):
                return

            try:
                request_line, req_headers = _parse_headers(raw_head[:-4])
            except ValueError:
                await self._send_simple(writer, "400 Bad Request", "text/plain; charset=utf-8", b"Bad Request")
                return

            parts = request_line.split(" ")
            if len(parts) != 3 or not parts[2].startswith("HTTP/1."):
                await self._send_simple(writer, "400 Bad Request", "text/plain; charset=utf-8", b"Bad Request")
                return
            method, target, version = parts

            expected_host = f"127.0.0.1:{self._port}"
            host_values = [v for k, v in req_headers if k.lower() == "host"]
            if len(host_values) != 1 or host_values[0].strip() != expected_host:
                await self._send_simple(writer, "403 Forbidden", "text/plain; charset=utf-8", b"Invalid Host")
                return

            if method.upper() == "GET" and target == THEME_BRIDGE_PATH:
                palette, frosted, transparent_host = self.current_theme()
                extra_ctx = self._theme_context_provider() if self._theme_context_provider else None
                script_bytes = build_theme_bridge_js(palette, frosted, transparent_host, extra_ctx)
                await self._send_simple(
                    writer,
                    "200 OK",
                    "application/javascript; charset=utf-8",
                    script_bytes,
                )
                return

            if method.upper() == "POST" and target == THEME_API_PATH:
                if self._theme_update_handler is None:
                    await self._send_simple(
                        writer,
                        "404 Not Found",
                        "application/json; charset=utf-8",
                        b'{"error":"Standalone theme switcher disabled"}',
                    )
                    return
                body_len = 0
                for k, v in req_headers:
                    if k.lower() == "content-length":
                        try:
                            body_len = max(0, int(v.strip()))
                        except ValueError:
                            body_len = 0
                        break
                if body_len > 4096:
                    await self._send_simple(
                        writer,
                        "413 Payload Too Large",
                        "application/json; charset=utf-8",
                        b'{"error":"Payload too large"}',
                    )
                    return
                raw_body = await reader.readexactly(body_len) if body_len > 0 else b"{}"
                try:
                    payload = json.loads(raw_body.decode("utf-8"))
                    if not isinstance(payload, dict):
                        raise ValueError("JSON object required")
                    result = self._theme_update_handler(payload)
                    resp_body = json.dumps(result, ensure_ascii=False).encode("utf-8")
                    await self._send_simple(writer, "200 OK", "application/json; charset=utf-8", resp_body)
                except Exception as error:
                    err_body = json.dumps({"error": str(error)}, ensure_ascii=False).encode("utf-8")
                    await self._send_simple(writer, "400 Bad Request", "application/json; charset=utf-8", err_body)
                return

            with self._lock:
                upstream = self._upstream
                status_message = self._status_message
                managed_cookies = dict(upstream.cookies or {}) if upstream else {}

            if upstream is None:
                safe_msg = html.escape(status_message)
                page = (
                    "<!doctype html><html lang='zh-CN'><head><meta charset='utf-8'>"
                    "<title>T3 Code</title>"
                    "<style>body{margin:0;padding:32px;font:14px/1.6 system-ui,sans-serif;"
                    "background:#0f172a;color:#e2e8f0}main{max-width:520px;margin:10vh auto;"
                    "padding:24px;border-radius:12px;background:#1e293b;border:1px solid #334155}"
                    "h1{margin:0 0 8px;font-size:18px}p{margin:0;color:#cbd5e1}</style>"
                    "</head><body><main><h1>T3 Code 本地代理已就绪</h1>"
                    f"<p>{safe_msg}</p></main></body></html>"
                ).encode("utf-8")
                await self._send_simple(writer, "503 Service Unavailable", "text/html; charset=utf-8", page)
                return

            upstream_port = upstream.port
            upstream_host = f"127.0.0.1:{upstream_port}"
            upstream_origin = f"http://{upstream_host}"
            proxy_origin = f"http://{expected_host}"
            is_ws = _is_websocket_upgrade(req_headers)

            try:
                up_reader, up_writer = await asyncio.wait_for(
                    asyncio.open_connection("127.0.0.1", upstream_port),
                    timeout=10.0,
                )
                upstream_writer = up_writer
            except (OSError, asyncio.TimeoutError) as error:
                self._log(f"proxy upstream connect failed (port={upstream_port}): {error}")
                await self._send_simple(
                    writer,
                    "502 Bad Gateway",
                    "text/plain; charset=utf-8",
                    b"T3 Code upstream is unavailable.",
                )
                return

            is_html_nav = not is_ws and method.upper() == "GET" and _is_html_navigation_path(target)
            out_headers: list[tuple[str, str]] = []
            client_cookie = ""
            content_length = 0
            is_chunked_req = False

            for name, value in req_headers:
                lower = name.lower()
                if lower == "host":
                    out_headers.append(("Host", upstream_host))
                elif lower == "origin":
                    out_headers.append(("Origin", upstream_origin))
                elif lower == "referer":
                    if value.startswith(proxy_origin):
                        out_headers.append(("Referer", upstream_origin + value[len(proxy_origin):]))
                    else:
                        out_headers.append(("Referer", upstream_origin + "/"))
                elif lower == "sec-fetch-site":
                    out_headers.append(("Sec-Fetch-Site", "same-origin"))
                elif lower == "cookie":
                    client_cookie = f"{client_cookie}; {value}" if client_cookie else value
                elif lower == "connection":
                    if is_ws:
                        out_headers.append((name, value))
                elif lower == "keep-alive":
                    continue
                elif lower == "accept-encoding" and is_html_nav:
                    continue
                elif lower == "content-length":
                    try:
                        content_length = max(0, int(value.strip()))
                    except ValueError:
                        content_length = 0
                    out_headers.append((name, value))
                elif lower == "transfer-encoding":
                    if "chunked" in value.lower():
                        is_chunked_req = True
                    out_headers.append((name, value))
                else:
                    out_headers.append((name, value))

            if not is_ws:
                out_headers.append(("Connection", "close"))

            merged_cookie = _merge_cookie_header(client_cookie, managed_cookies)
            if merged_cookie:
                out_headers.append(("Cookie", merged_cookie))

            req_head_bytes = (
                f"{method} {target} {version}\r\n"
                + "".join(f"{k}: {v}\r\n" for k, v in out_headers)
                + "\r\n"
            ).encode("iso-8859-1")
            up_writer.write(req_head_bytes)
            await up_writer.drain()

            if is_ws:
                up_raw_head = await asyncio.wait_for(_read_http_head(up_reader), timeout=15.0)
                status_line, resp_headers = _parse_headers(up_raw_head[:-4])
                self._capture_upstream_cookies(upstream, resp_headers)
                client_resp_headers = self._rewrite_response_headers(
                    resp_headers, upstream_port, is_ws=True
                )
                resp_bytes = (
                    f"{status_line}\r\n"
                    + "".join(f"{k}: {v}\r\n" for k, v in client_resp_headers)
                    + "\r\n"
                ).encode("iso-8859-1")
                writer.write(resp_bytes)
                await writer.drain()

                status_parts = status_line.split(" ", 2)
                if len(status_parts) >= 2 and status_parts[1] == "101":
                    t1 = asyncio.create_task(_pipe_stream(reader, up_writer))
                    t2 = asyncio.create_task(_pipe_stream(up_reader, writer))
                    done, pending = await asyncio.wait({t1, t2}, return_when=asyncio.FIRST_COMPLETED)
                    for task in pending:
                        task.cancel()
                    await asyncio.gather(*done, *pending, return_exceptions=True)
                else:
                    await _pipe_stream(up_reader, writer)
                return

            if is_chunked_req:
                await _forward_chunked_body(reader, up_writer)
            elif content_length > 0:
                await _forward_exact_body(reader, up_writer, content_length)

            while True:
                up_raw_head = await asyncio.wait_for(_read_http_head(up_reader), timeout=120.0)
                status_line, resp_headers = _parse_headers(up_raw_head[:-4])
                status_parts = status_line.split(" ", 2)
                code = int(status_parts[1]) if len(status_parts) >= 2 and status_parts[1].isdigit() else 200
                if 100 <= code < 200 and code != 101:
                    continue
                break

            self._capture_upstream_cookies(upstream, resp_headers)
            client_resp_headers = self._rewrite_response_headers(
                resp_headers, upstream_port, is_ws=False
            )

            if is_html_nav and code == 200 and self._should_inject_theme_html(resp_headers):
                html_body = await self._read_upstream_html(up_reader, resp_headers)
                if html_body is not None:
                    injected = inject_theme_script(html_body)
                    filtered_headers = [
                        (k, v)
                        for k, v in client_resp_headers
                        if k.lower() not in ("content-length", "transfer-encoding")
                    ]
                    filtered_headers.append(("Content-Length", str(len(injected))))
                    resp_bytes = (
                        f"{status_line}\r\n"
                        + "".join(f"{k}: {v}\r\n" for k, v in filtered_headers)
                        + "\r\n"
                    ).encode("iso-8859-1")
                    writer.write(resp_bytes + injected)
                    await writer.drain()
                    return

            resp_bytes = (
                f"{status_line}\r\n"
                + "".join(f"{k}: {v}\r\n" for k, v in client_resp_headers)
                + "\r\n"
            ).encode("iso-8859-1")
            writer.write(resp_bytes)
            await writer.drain()

            if method.upper() != "HEAD" and code not in (204, 304):
                await _pipe_stream(up_reader, writer)

        except (ConnectionError, OSError, asyncio.CancelledError, asyncio.TimeoutError):
            pass
        finally:
            if upstream_writer is not None:
                upstream_writer.close()
                try:
                    await upstream_writer.wait_closed()
                except OSError:
                    pass
            writer.close()
            try:
                await writer.wait_closed()
            except OSError:
                pass

    def _capture_upstream_cookies(self, upstream: UpstreamTarget, resp_headers: list[tuple[str, str]]) -> None:
        updates: dict[str, str] = {}
        for name, value in resp_headers:
            if name.lower() == "set-cookie":
                updates.update(_extract_set_cookie_pairs(value))
        if updates:
            with self._lock:
                if self._upstream is upstream:
                    if self._upstream.cookies is None:
                        self._upstream.cookies = {}
                    self._upstream.cookies.update(updates)

    def _rewrite_response_headers(
        self,
        resp_headers: list[tuple[str, str]],
        upstream_port: int,
        *,
        is_ws: bool,
    ) -> list[tuple[str, str]]:
        proxy_origin = f"http://127.0.0.1:{self._port}"
        upstream_prefixes = (
            f"http://127.0.0.1:{upstream_port}",
            f"http://localhost:{upstream_port}",
        )
        rewritten: list[tuple[str, str]] = []
        for name, value in resp_headers:
            lower = name.lower()
            if lower in STRIP_RESPONSE_HEADERS:
                continue
            if lower == "connection":
                if is_ws:
                    rewritten.append((name, value))
                continue
            if lower == "keep-alive":
                continue
            if lower == "set-cookie":
                rewritten.append((name, _relax_set_cookie_for_loopback(value)))
                continue
            if lower == "location":
                replaced = value
                for prefix in upstream_prefixes:
                    if replaced.startswith(prefix):
                        replaced = proxy_origin + replaced[len(prefix):]
                        break
                rewritten.append((name, replaced))
                continue
            rewritten.append((name, value))
        if not is_ws:
            rewritten.append(("Connection", "close"))
        return rewritten

    @staticmethod
    def _should_inject_theme_html(resp_headers: list[tuple[str, str]]) -> bool:
        content_type = ""
        content_encoding = ""
        content_length = 0
        for name, value in resp_headers:
            lower = name.lower()
            if lower == "content-type":
                content_type = value.lower()
            elif lower == "content-encoding":
                content_encoding = value.lower().strip()
            elif lower == "content-length":
                try:
                    content_length = int(value.strip())
                except ValueError:
                    content_length = 0
        if not content_type.startswith("text/html"):
            return False
        if content_encoding and content_encoding != "identity":
            return False
        if content_length > MAX_HTML_INJECT_BYTES:
            return False
        return True

    @staticmethod
    async def _read_upstream_html(
        reader: asyncio.StreamReader,
        resp_headers: list[tuple[str, str]],
    ) -> bytes | None:
        is_chunked = any(
            k.lower() == "transfer-encoding" and "chunked" in v.lower()
            for k, v in resp_headers
        )
        buf = bytearray()
        if is_chunked:
            while True:
                size_line = await reader.readline()
                if not size_line:
                    break
                size_token = size_line.split(b";", 1)[0].strip()
                size = int(size_token, 16)
                if size == 0:
                    while True:
                        trailer = await reader.readline()
                        if trailer in (b"\r\n", b"\n", b""):
                            break
                    break
                if len(buf) + size > MAX_HTML_INJECT_BYTES:
                    return None
                chunk = await reader.readexactly(size)
                buf.extend(chunk)
                await reader.readexactly(2)
            return bytes(buf)

        content_length: int | None = None
        for k, v in resp_headers:
            if k.lower() == "content-length":
                try:
                    content_length = max(0, int(v.strip()))
                except ValueError:
                    content_length = None
                break
        if content_length is not None:
            if content_length > MAX_HTML_INJECT_BYTES:
                return None
            return await reader.readexactly(content_length) if content_length else b""
        while True:
            data = await reader.read(STREAM_CHUNK)
            if not data:
                break
            if len(buf) + len(data) > MAX_HTML_INJECT_BYTES:
                return None
            buf.extend(data)
        return bytes(buf)
