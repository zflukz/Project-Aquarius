"""HTTP server of the control API (stdlib ThreadingHTTPServer). Routes -> handlers.py."""
import json
import os
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

from .handlers import do_command, do_mission, do_preview
from .jobs import CTRL, Conflict

MAX_BODY = 256 * 1024


class Handler(BaseHTTPRequestHandler):
    server_version = "aquarius-control/1"

    def log_message(self, fmt, *args):   # no access log per poll
        pass

    def send(self, code, data):
        raw = json.dumps(data).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def do_GET(self):
        url = urlparse(self.path)
        if url.path == "/api/health":
            return self.send(200, {"ok": True})
        if url.path == "/api/state":
            try:
                since = int(parse_qs(url.query).get("since", ["0"])[0])
            except ValueError:
                since = 0
            return self.send(200, CTRL.snapshot(since))
        self.send(404, {"error": "not found"})

    def do_POST(self):
        routes = {"/api/preview": do_preview, "/api/mission": do_mission, "/api/command": do_command}
        fn = routes.get(urlparse(self.path).path)
        if not fn:
            return self.send(404, {"error": "not found"})
        if not self.headers.get("Content-Type", "").startswith("application/json"):
            return self.send(415, {"error": "Content-Type must be application/json"})
        size = int(self.headers.get("Content-Length") or 0)
        if size > MAX_BODY:
            return self.send(413, {"error": "body too large"})
        try:
            body = json.loads(self.rfile.read(size) or b"{}")
            if not isinstance(body, dict):
                raise ValueError("body must be a JSON object")
            self.send(200, fn(body))
        except Conflict as e:
            self.send(409, {"error": str(e)})
        except (ValueError, json.JSONDecodeError) as e:
            CTRL.add(f"refused: {e}")
            self.send(400, {"error": str(e)})
        except Exception as e:   # keep the server alive; show the error in the UI
            CTRL.add(f"error: {e!r}")
            self.send(500, {"error": repr(e)})


def main():
    bind = os.environ.get("CONTROL_API_BIND", "127.0.0.1")
    port = int(os.environ.get("CONTROL_API_PORT", "8086"))
    srv = ThreadingHTTPServer((bind, port), Handler)
    srv.daemon_threads = True
    CTRL.add(f"control API listening on {bind}:{port}")
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        CTRL.stop_job()


