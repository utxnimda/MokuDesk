"""A read-only, loopback-only view of the current task logs."""

import html
import secrets
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


_STATUS = {"queued": "排队中", "waiting": "等待资源", "running": "进行中", "cancelling": "取消中",
           "cancelled": "已取消", "failed": "失败", "succeeded": "已完成", "completed": "已完成",
           "interrupted": "已中断", "unknown": "状态未知"}

_PAGE = """<!doctype html><html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><meta http-equiv="refresh" content="4">
<title>任务日志</title><style>
:root{color-scheme:light dark;font:14px/1.5 system-ui,sans-serif}body{margin:10px}
section+section{margin-top:1.5em}h2{font:600 1em system-ui;margin:0}span{font-weight:400}
p{margin:.35em 0}pre{font:12px/1.55 Consolas,monospace;white-space:pre-wrap;overflow-wrap:anywhere;
padding:.7em;border:1px solid GrayText;border-radius:4px;margin:.4em 0}
</style></head><body>"""


def _page(tasks):
    groups = []
    for task in tasks:
        title = html.escape(str(task.get("label") or task.get("id", "任务")))
        raw_status = task.get("status", "")
        status = html.escape(str(_STATUS.get(raw_status, raw_status)))
        detail = html.escape(str(task.get("detail", "")))
        lines = task.get("logs", [])
        log = html.escape("\n".join(str(line) for line in lines))
        groups.append(f"<section><h2>{title} <span>{status}</span></h2>"
                      + (f"<p>{detail}</p>" if detail else "")
                      + (f"<pre>{log}</pre>" if log else "<p>暂无日志。</p>") + "</section>")
    return _PAGE + ("".join(groups) or "<p>暂无任务。</p>") + "</body></html>"


class Monitor:
    def __init__(self, tasks_callable):
        self._tasks = tasks_callable
        self._lock = threading.Lock()
        self._server = None
        self._closed = False
        self._url = ""

    def url(self) -> str:
        with self._lock:
            if self._closed:
                raise RuntimeError("任务日志服务已关闭。")
            if self._server is not None:
                return self._url
            secret_path = ("/logs/" + secrets.token_urlsafe(32)).encode("ascii")
            tasks = self._tasks

            class Handler(BaseHTTPRequestHandler):
                timeout = 3

                def log_message(self, format, *args):
                    # The request path is a per-session access token.
                    pass

                def respond(self, status, body=""):
                    data = body.encode("utf-8")
                    self.send_response_only(status)
                    self.send_header("Content-Type", "text/html; charset=utf-8")
                    self.send_header("Content-Length", str(len(data)))
                    self.send_header("X-Content-Type-Options", "nosniff")
                    self.send_header("Cache-Control", "no-store")
                    self.send_header("Referrer-Policy", "no-referrer")
                    self.send_header("Content-Security-Policy",
                                     "default-src 'none'; style-src 'unsafe-inline'; "
                                     "base-uri 'none'; form-action 'none'; object-src 'none'")
                    if status == 405:
                        self.send_header("Allow", "GET")
                    self.end_headers()
                    if data:
                        self.wfile.write(data)

                def do_GET(self):
                    authority = f"127.0.0.1:{self.server.server_port}"
                    if self.headers.get_all("Host") != [authority]:
                        self.respond(403)
                        return
                    if not secrets.compare_digest(self.path.encode("latin-1"), secret_path):
                        self.respond(404)
                        return
                    try:
                        page = _page(tasks())
                    except Exception:
                        self.respond(503, _PAGE + "<p>读取日志失败，将自动重试。</p></body></html>")
                        return
                    self.respond(200, page)

                def unsupported(self):
                    self.respond(405)

                do_POST = do_HEAD = do_PUT = do_DELETE = do_PATCH = do_OPTIONS = unsupported

            server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
            try:
                threading.Thread(target=server.serve_forever, kwargs={"poll_interval": .1},
                                 name="ue-launcher-log-view", daemon=True).start()
            except RuntimeError:
                server.server_close()
                raise
            self._server = server
            self._url = f"http://127.0.0.1:{server.server_port}{secret_path.decode('ascii')}"
            return self._url

    def close(self):
        with self._lock:
            self._closed = True
            server, self._server = self._server, None
        if server is not None:
            server.shutdown()
            server.server_close()
