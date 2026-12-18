"""Read-only page for the hostApi 2 template. No workspace files are served."""
from html import escape
from http.server import BaseHTTPRequestHandler, HTTPServer
import secrets
from threading import Thread

from opendesk_worker.protocol import ProtocolError
from opendesk_worker.registry import MethodResult


def register_preview(registry, method, get_store):
    route = "/" + secrets.token_urlsafe(32)
    server = None
    thread = None
    stopped = False

    class Preview(BaseHTTPRequestHandler):
        timeout = 2

        def log_message(self, *args):
            # Do not record the per-session URL or user content.
            pass

        def do_GET(self):
            if (self.headers.get("Host") != "127.0.0.1:" + str(self.server.server_port)
                    or self.path != route):
                self.send_error(404)
                return
            try:
                note = escape(get_store().get()["note"])
            except Exception:
                self.send_error(500, "Could not read saved state")
                return
            page = ('<!doctype html><html lang="zh-CN"><meta charset="utf-8">'
                    '<meta name="color-scheme" content="light dark"><body>'
                    '<strong>已保存的内容</strong><pre>' + note + '</pre></body></html>').encode()
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(page)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("Referrer-Policy", "no-referrer")
            self.send_header("Content-Security-Policy", "default-src 'none'; base-uri 'none'; form-action 'none'")
            self.end_headers()
            self.wfile.write(page)

    def open_preview(params):
        nonlocal server, thread
        if params or stopped:
            raise ProtocolError("INVALID_PARAMS", "Preview unavailable or unexpected arguments.")
        if server is None:
            candidate = HTTPServer(("127.0.0.1", 0), Preview)
            thread = Thread(target=candidate.serve_forever, args=(0.05,), daemon=True)
            try:
                thread.start()
            except Exception:
                candidate.server_close()
                raise
            server = candidate
        return MethodResult({"url": f"http://127.0.0.1:{server.server_port}{route}"})

    def prepare_shutdown(params):
        nonlocal stopped, server
        if params:
            raise ProtocolError("INVALID_PARAMS", "Unexpected shutdown arguments.")
        stopped = True
        if server is not None:
            server.shutdown()
            server.server_close()
            thread.join()
            server = None
        return MethodResult({"ready": True})

    registry.register("module.webapp", open_preview)
    registry.register("module.prepareShutdown", prepare_shutdown)
    registry.register(method, open_preview)
