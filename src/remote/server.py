"""Remote control for a phone / tablet on the local network (opt-in, off by default).

- Serves one responsive page + a tiny JSON API from the Python standard library (no extra server).
- Every request needs the secret key (in the link / QR code; then kept in a cookie). Constant-time compare.
- LAN only: the app never connects out; this only ACCEPTS connections. No internet, no cloud.
- Thread-safety: HTTP handlers never touch Qt. They read a state snapshot (a plain dict, replaced atomically
  by the GUI thread) and hand commands to the GUI thread through a queued Qt signal.
"""
from __future__ import annotations

import hmac
import json
import logging
import secrets
import socket
import threading
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from PySide6.QtCore import QObject, Signal

log = logging.getLogger(__name__)
PAGE = Path(__file__).with_name("remote.html")
ALLOWED = {"start", "stop", "swap", "set_source", "set_target", "clear", "audience_toggle",
           "audience_fullscreen", "text_size", "set",
           "session_title", "new_session", "speaker", "speaker_add", "speaker_remove"}     # "set": only the keys in REMOTE_SETTINGS (checked
#                                                            again, with allowed values, on the GUI thread)


class RemoteBridge(QObject):
    command = Signal(dict)            # emitted from server threads -> delivered queued on the GUI thread


def lan_addresses() -> list[str]:
    """Private IPv4 addresses of this PC (what a phone on the same Wi-Fi can reach)."""
    ips = set()
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            ips.add(info[4][0])
    except OSError:
        pass
    priv = [ip for ip in ips if ip.startswith(("192.168.", "10.")) or
            (ip.startswith("172.") and 16 <= int(ip.split(".")[1]) <= 31)]
    return sorted(priv) or ["127.0.0.1"]


class RemoteServer:
    def __init__(self, bridge: RemoteBridge, port: int = 8765, key: str | None = None, host: str = "0.0.0.0"):
        self.bridge = bridge
        self.key = key or secrets.token_urlsafe(12)
        self.state: dict = {}
        self.requests = 0
        self.denied = 0
        server = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, fmt, *args):          # quiet; counted instead
                pass

            def _authorized(self) -> bool:
                q = parse_qs(urlparse(self.path).query)
                given = (q.get("k") or [""])[0]
                if not given:
                    c = SimpleCookie(self.headers.get("Cookie", ""))
                    given = c["stt_key"].value if "stt_key" in c else ""
                ok = hmac.compare_digest(given.encode(), server.key.encode())
                if not ok:
                    server.denied += 1
                return ok

            def _send(self, code: int, body: bytes, ctype: str, extra: dict | None = None):
                self.send_response(code)
                self.send_header("Content-Type", ctype)
                self.send_header("Cache-Control", "no-store")
                self.send_header("X-Content-Type-Options", "nosniff")
                self.send_header("Referrer-Policy", "no-referrer")
                for k, v in (extra or {}).items():
                    self.send_header(k, v)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def do_GET(self):
                server.requests += 1
                if not self._authorized():
                    return self._send(403, b"Remote control: key missing or wrong. Scan the QR code in the app.",
                                      "text/plain; charset=utf-8")
                path = urlparse(self.path).path
                if path in ("/", "/index.html"):
                    cookie = f"stt_key={server.key}; Path=/; SameSite=Strict; HttpOnly"
                    return self._send(200, PAGE.read_bytes(), "text/html; charset=utf-8", {"Set-Cookie": cookie})
                if path == "/api/state":
                    return self._send(200, json.dumps(server.state, ensure_ascii=False).encode(),
                                      "application/json; charset=utf-8")
                self._send(404, b"not found", "text/plain")

            def do_POST(self):
                server.requests += 1
                if not self._authorized():
                    return self._send(403, b"forbidden", "text/plain")
                if urlparse(self.path).path != "/api/cmd":
                    return self._send(404, b"not found", "text/plain")
                try:
                    n = min(int(self.headers.get("Content-Length", "0")), 4096)
                    cmd = json.loads(self.rfile.read(n) or b"{}")
                    if not isinstance(cmd, dict) or cmd.get("cmd") not in ALLOWED:
                        return self._send(400, b'{"ok":false,"error":"unknown command"}', "application/json")
                except (ValueError, json.JSONDecodeError):
                    return self._send(400, b'{"ok":false,"error":"bad request"}', "application/json")
                server.bridge.command.emit(cmd)          # queued to the GUI thread
                self._send(200, b'{"ok":true}', "application/json")

        self.httpd = ThreadingHTTPServer((host, port), Handler)
        self.httpd.daemon_threads = True
        self.port = self.httpd.server_address[1]
        self._t = threading.Thread(target=self.httpd.serve_forever, name="remote-http", daemon=True)

    def start(self):
        self._t.start()
        log.info("remote control listening on port %d", self.port)

    def stop(self):
        self.httpd.shutdown()
        self.httpd.server_close()

    def urls(self) -> list[str]:
        return [f"http://{ip}:{self.port}/?k={self.key}" for ip in lan_addresses()]
