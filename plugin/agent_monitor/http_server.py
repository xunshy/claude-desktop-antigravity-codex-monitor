"""Local read-only dashboard: http://127.0.0.1:18423 (loopback only, Host header checked)."""

from __future__ import annotations

import json
import os
import pathlib
import threading
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

from . import __version__, api

DEFAULT_PORT = 18423
APP_HTML = pathlib.Path(__file__).resolve().parent.parent / "ui" / "app.html"
_lock = threading.Lock()
_url: str | None = None


class Handler(BaseHTTPRequestHandler):
    server_version = f"agent-monitor/{__version__}"

    def log_message(self, *args) -> None:  # keep stdio clean (MCP uses stdout)
        pass

    def parse_request(self) -> bool:
        if not super().parse_request():
            return False
        port = self.server.server_address[1]
        hosts = self.headers.get_all("Host", [])
        allowed = {f"127.0.0.1:{port}", f"localhost:{port}", f"[::1]:{port}"}
        if len(hosts) != 1 or hosts[0].lower() not in allowed:  # blocks DNS-rebinding
            self.send_error(403)
            return False
        return True

    def _send(self, code: int, body: bytes, ctype: str) -> None:
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        self.wfile.write(body)

    def _json(self, data, code: int = 200) -> None:
        self._send(code, json.dumps(data, ensure_ascii=False, default=str).encode("utf-8"),
                   "application/json; charset=utf-8")

    def do_GET(self) -> None:
        url = urlparse(self.path)
        q = {k: v[-1] for k, v in parse_qs(url.query).items()}
        try:
            if url.path in ("/", "/index.html"):
                self._send(200, APP_HTML.read_bytes(), "text/html; charset=utf-8")
            elif url.path == "/api/health":
                self._json({"ok": True, "app": "agent-monitor", "version": __version__})
            elif url.path == "/api/state":
                self._json(api.poll(fingerprint=q.get("fp", ""), focus=q.get("focus", ""),
                                    limit=int(q.get("limit") or 15), agents=q.get("agents")))
            elif url.path == "/api/session":
                text, summary = api.session_info(q.get("key", ""), max_events=int(q.get("max_events") or 20))
                self._json({"text": text, "session": summary}, 200 if summary else 404)
            else:
                self.send_error(404)
        except (ValueError, OSError) as exc:
            self._json({"error": str(exc)}, 500)


def make_server(port: int) -> ThreadingHTTPServer:
    server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    server.daemon_threads = True
    return server


def _is_ours(port: int) -> bool:
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/health", timeout=1.5) as r:
            return json.loads(r.read().decode()).get("app") == "agent-monitor"
    except (OSError, ValueError):
        return False


def ensure_background(port: int | None = None) -> str:
    """Start the dashboard on a daemon thread once per process and return its URL ('' if impossible)."""
    global _url
    with _lock:
        if _url:
            return _url
        base = int(port or os.environ.get("AGENT_MONITOR_PORT") or DEFAULT_PORT)
        for candidate in range(base, base + 10):
            try:
                server = make_server(candidate)
            except OSError:
                if _is_ours(candidate):  # another monitor instance already serves the same data
                    _url = f"http://127.0.0.1:{candidate}/"
                    return _url
                continue
            threading.Thread(target=server.serve_forever, name="agent-monitor-http", daemon=True).start()
            _url = f"http://127.0.0.1:{candidate}/"
            return _url
        return ""


def serve_forever(port: int | None = None) -> None:
    port = int(port or os.environ.get("AGENT_MONITOR_PORT") or DEFAULT_PORT)
    server = make_server(port)
    print(f"Agent Monitor dashboard: http://127.0.0.1:{port}/  (Ctrl+C to stop)", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
