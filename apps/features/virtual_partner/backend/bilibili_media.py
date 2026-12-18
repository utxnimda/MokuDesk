"""Bounded loopback HTTP media proxy for inline Bilibili MP4 playback inside the partner chat."""
from __future__ import annotations

from dataclasses import dataclass
import http.client
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import re
import threading
import time
from urllib.parse import urlsplit
from uuid import uuid4
from . import transport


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
_MAX_STREAM_BYTES = 2 * 1024 * 1024 * 1024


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
        if parsed.port == 0:
            return False
    except ValueError:
        return False
    if parsed.scheme not in ('http', 'https') or not parsed.hostname or parsed.username is not None:
        return False
    host = parsed.hostname.lower()
    if any(host.endswith(suffix) for suffix in _ALLOWED_CDN_SUFFIXES):
        return True
    return False


class BilibiliMediaProxy:
    """On-demand 127.0.0.1 HTTP server that streams validated Bilibili MP4 URLs with Referer & Range support."""

    def __init__(self):
        self._lock = threading.RLock()
        self._entries: dict[str, _StreamEntry] = {}
        self._server: ThreadingHTTPServer | None = None
        self._thread: threading.Thread | None = None
        self._port: int = 0
        self._stop = threading.Event()

    def _ensure_started(self) -> int:
        with self._lock:
            if self._server is not None:
                return self._port
            proxy = self
            stopped = self._stop = threading.Event()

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
                    tls = parsed.scheme == 'https'
                    deadline = time.monotonic() + 12
                    stream_deadline = time.monotonic() + _TTL_SECONDS
                    sent_headers = False
                    try:
                        with transport.connect(parsed.hostname, deadline, tls=tls,
                                               port=parsed.port or (443 if tls else 80)) as sock:
                            with transport.request(
                                sock, parsed.hostname, deadline, 'HEAD' if head_only else 'GET',
                                req_path, headers, port=parsed.port, tls=tls,
                                stream_deadline=stream_deadline, stopped=stopped,
                            ) as upstream:
                                if (upstream.status not in (200, 206)
                                        or upstream.getheader('Content-Encoding', 'identity').lower() != 'identity'
                                        or (upstream.length or 0) > _MAX_STREAM_BYTES):
                                    raise OSError('Rejected media response')
                                self.send_response(upstream.status)
                                self.send_header('Content-Type', upstream.getheader('Content-Type') or 'video/mp4')
                                self.send_header('Accept-Ranges', 'bytes')
                                self.send_header('Cache-Control', 'no-store')
                                if upstream.length is None:
                                    self.close_connection = True
                                    self.send_header('Connection', 'close')
                                for hdr in ('Content-Length', 'Content-Range'):
                                    val = upstream.getheader(hdr)
                                    if val:
                                        self.send_header(hdr, val)
                                sent_headers = True
                                self.end_headers()
                                if not head_only:
                                    budget = _MAX_STREAM_BYTES
                                    while chunk := upstream.read(min(65536, budget + 1)):
                                        budget -= len(chunk)
                                        if budget < 0 or stopped.is_set():
                                            raise OSError('Media relay interrupted')
                                        self.connection.settimeout(min(12, transport.remaining(stream_deadline)))
                                        self.wfile.write(chunk)
                                    if upstream.length not in (None, 0):
                                        raise transport.IncompleteBody
                    except (OSError, http.client.HTTPException):
                        self.close_connection = True
                        if not sent_headers:
                            self.send_response(502)
                            self.send_header('Content-Length', '0')
                            self.end_headers()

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
            self._stop.set()
            self._entries.clear()
        if server is not None:
            try:
                server.shutdown()
                server.server_close()
            except OSError:
                pass
        if thread is not None and thread.is_alive():
            thread.join(timeout=1.0)
