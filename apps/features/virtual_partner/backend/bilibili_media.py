"""Bounded loopback HTTP media proxy for inline Bilibili MP4 playback inside the partner chat."""
from __future__ import annotations

from dataclasses import dataclass
import http.client
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import ipaddress
import re
import socket
import ssl
import threading
import time
from urllib.parse import urlsplit
from uuid import uuid4


_ALLOWED_CDN_SUFFIXES = (
    '.bilivideo.com',
    '.bilivideo.cn',
    '.hdslb.com',
    '.akamaized.net',
    '.szbdyd.com',
)
_USER_AGENT = 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/130.0.0.0 Safari/537.36'
_TOKEN_RE = re.compile(r'^/stream/([0-9a-f]{32})\.mp4$')
_TTL_SECONDS = 20 * 60
_MAX_ENTRIES = 12


@dataclass
class _StreamEntry:
    url: str
    referer: str
    expires_at: float


def is_safe_media_url(url: str) -> bool:
    if not isinstance(url, str) or len(url) > 4096 or any(c in url for c in '\r\n '):
        return False
    try:
        parsed = urlsplit(url)
    except ValueError:
        return False
    if parsed.scheme not in ('http', 'https') or not parsed.hostname or parsed.username is not None:
        return False
    host = parsed.hostname.lower()
    if any(host.endswith(suffix) for suffix in _ALLOWED_CDN_SUFFIXES):
        return True
    return False


def _connect_public(parsed, timeout: float = 12.0):
    host = parsed.hostname
    port = parsed.port or (443 if parsed.scheme == 'https' else 80)
    infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM, proto=socket.IPPROTO_TCP)
    if not infos:
        raise OSError('No DNS addresses')
    for _, _, _, _, addr in infos:
        ip = ipaddress.ip_address(addr[0])
        if not ip.is_global or ip.is_multicast or ip.is_reserved:
            raise OSError('Non-public CDN address rejected')
    last_err: OSError | None = None
    for family, socktype, proto, _, addr in infos:
        raw = socket.socket(family, socktype, proto)
        raw.settimeout(timeout)
        try:
            raw.connect(addr)
            if parsed.scheme == 'https':
                return ssl.create_default_context().wrap_socket(raw, server_hostname=host)
            return raw
        except OSError as exc:
            raw.close()
            last_err = exc
    raise last_err or OSError('Unable to connect to media CDN')


class BilibiliMediaProxy:
    """On-demand 127.0.0.1 HTTP server that streams validated Bilibili MP4 URLs with Referer & Range support."""

    def __init__(self):
        self._lock = threading.RLock()
        self._entries: dict[str, _StreamEntry] = {}
        self._server: ThreadingHTTPServer | None = None
        self._thread: threading.Thread | None = None
        self._port: int = 0

    def _ensure_started(self) -> int:
        with self._lock:
            if self._server is not None:
                return self._port
            proxy = self

            class Handler(BaseHTTPRequestHandler):
                protocol_version = 'HTTP/1.1'

                def log_message(self, *_args):
                    pass

                def do_HEAD(self):
                    self._relay(head_only=True)

                def do_GET(self):
                    self._relay(head_only=False)

                def _relay(self, *, head_only: bool):
                    match = _TOKEN_RE.fullmatch(self.path)
                    if not match:
                        self.send_response(404)
                        self.send_header('Content-Length', '0')
                        self.end_headers()
                        return
                    entry = proxy._lookup(match.group(1))
                    if entry is None:
                        self.send_response(404)
                        self.send_header('Content-Length', '0')
                        self.end_headers()
                        return
                    parsed = urlsplit(entry.url)
                    req_path = parsed.path + (f'?{parsed.query}' if parsed.query else '')
                    headers = {
                        'User-Agent': _USER_AGENT,
                        'Referer': entry.referer,
                        'Accept': '*/*',
                        'Accept-Encoding': 'identity',
                    }
                    rng = self.headers.get('Range')
                    if rng and re.fullmatch(r'bytes=\d*-\d*', rng.strip()):
                        headers['Range'] = rng.strip()
                    conn: http.client.HTTPConnection | None = None
                    try:
                        sock = _connect_public(parsed, timeout=12.0)
                        conn = (http.client.HTTPSConnection if parsed.scheme == 'https' else http.client.HTTPConnection)(
                            parsed.hostname, port=parsed.port
                        )
                        conn.sock = sock
                        conn.request('HEAD' if head_only else 'GET', req_path, headers=headers)
                        upstream = conn.getresponse()
                        if upstream.status not in (200, 206):
                            self.send_response(502)
                            self.send_header('Content-Length', '0')
                            self.end_headers()
                            return
                        self.send_response(upstream.status)
                        self.send_header('Content-Type', upstream.getheader('Content-Type') or 'video/mp4')
                        self.send_header('Accept-Ranges', 'bytes')
                        self.send_header('Cache-Control', 'no-store')
                        for hdr in ('Content-Length', 'Content-Range'):
                            val = upstream.getheader(hdr)
                            if val:
                                self.send_header(hdr, val)
                        self.end_headers()
                        if head_only:
                            return
                        while True:
                            chunk = upstream.read(65536)
                            if not chunk:
                                break
                            try:
                                self.wfile.write(chunk)
                            except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError, OSError):
                                break
                    except OSError:
                        try:
                            self.send_response(502)
                            self.send_header('Content-Length', '0')
                            self.end_headers()
                        except OSError:
                            pass
                    finally:
                        if conn is not None:
                            try:
                                conn.close()
                            except OSError:
                                pass

            server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
            server.daemon_threads = True
            self._server = server
            self._port = server.server_port
            self._thread = threading.Thread(target=server.serve_forever, kwargs={'poll_interval': 0.2}, name='bili-media-proxy', daemon=True)
            self._thread.start()
            return self._port

    def _lookup(self, token: str) -> _StreamEntry | None:
        now = time.monotonic()
        with self._lock:
            entry = self._entries.get(token)
            if entry is None:
                return None
            if entry.expires_at <= now:
                self._entries.pop(token, None)
                return None
            return entry

    def register(self, upstream_url: str, *, referer: str) -> str:
        if not is_safe_media_url(upstream_url):
            raise ValueError('MEDIA_URL_REJECTED')
        port = self._ensure_started()
        now = time.monotonic()
        token = uuid4().hex
        with self._lock:
            expired = [k for k, v in self._entries.items() if v.expires_at <= now]
            for k in expired:
                self._entries.pop(k, None)
            while len(self._entries) >= _MAX_ENTRIES:
                oldest = next(iter(self._entries))
                self._entries.pop(oldest, None)
            self._entries[token] = _StreamEntry(url=upstream_url, referer=referer, expires_at=now + _TTL_SECONDS)
        return f'http://127.0.0.1:{port}/stream/{token}.mp4'

    def close(self) -> None:
        with self._lock:
            server = self._server
            thread = self._thread
            self._server = None
            self._thread = None
            self._entries.clear()
        if server is not None:
            try:
                server.shutdown()
                server.server_close()
            except OSError:
                pass
        if thread is not None and thread.is_alive():
            thread.join(timeout=1.0)
