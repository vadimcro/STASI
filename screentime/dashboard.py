# Project: STASI
# Date: 2026-12-22
# Author: Vadim K.Riez

"""Serve the observe-only panel on the monitored PC's loopback interface."""
from functools import partial
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from secrets import compare_digest, token_urlsafe
from urllib.parse import urlsplit
import json

HOST = "127.0.0.1"
ASSET_DIRECTORY = Path(__file__).with_name("assets")
ASSETS = {
    "/": ("index.html", "text/html; charset=utf-8"),
    "/panel.css": ("panel.css", "text/css; charset=utf-8"),
    "/panel.js": ("panel.js", "text/javascript; charset=utf-8"),
}


class PanelHandler(BaseHTTPRequestHandler):
    def __init__(self, *args, pilot, origin, token, **kwargs):
        self.pilot = pilot
        self.origin = origin
        self.token = token
        self.expected_host = urlsplit(origin).netloc
        super().__init__(*args, **kwargs)

    def setup(self):
        self.request.settimeout(5)
        super().setup()

    def log_message(self, format, *args):
        pass

    def _reply(self, status, body, content_type):
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header(
            "Content-Security-Policy",
            "default-src 'none'; script-src 'self'; style-src 'self'; connect-src 'self'; "
            "base-uri 'none'; frame-ancestors 'none'; form-action 'self'",
        )
        self.end_headers()
        self.wfile.write(body)

    def _json(self, status, payload):
        self._reply(status, json.dumps(payload, allow_nan=False).encode(), "application/json; charset=utf-8")

    def _valid_host(self):
        if self.headers.get("Host") == self.expected_host:
            return True
        self._json(HTTPStatus.FORBIDDEN, {"error": "Open the panel at its local address."})
        return False

    def do_GET(self):
        if not self._valid_host():
            return
        if self.path == "/api/state":
            self._json(HTTPStatus.OK, self.pilot.snapshot())
            return
        asset = ASSETS.get(self.path)
        if not asset:
            self._json(HTTPStatus.NOT_FOUND, {"error": "Page not found."})
            return
        name, content_type = asset
        body = (ASSET_DIRECTORY / name).read_bytes()
        if self.path == "/":
            body = body.replace(b"__PANEL_TOKEN__", self.token.encode())
        self._reply(HTTPStatus.OK, body, content_type)

    def do_POST(self):
        if not self._valid_host():
            return
        token = self.headers.get("X-Panel-Token", "")
        if (
            self.headers.get("Origin") != self.origin or not token.isascii()
            or not compare_digest(token, self.token)
        ):
            self._json(HTTPStatus.FORBIDDEN, {"error": "Reload the local panel and try again."})
            return
        if self.path not in ("/api/schedule", "/api/preview"):
            self._json(HTTPStatus.NOT_FOUND, {"error": "Page not found."})
            return
        try:
            length = int(self.headers.get("Content-Length", "0"))
            if self.headers.get_content_type() != "application/json" or not 0 < length <= 16384:
                raise ValueError("Invalid request size or content type.")
            payload = json.loads(self.rfile.read(length))
            if self.path == "/api/schedule":
                self.pilot.set_schedule(payload)
            elif payload == {}:
                self.pilot.request_preview()
            else:
                raise ValueError("Invalid preview request.")
        except (ValueError, UnicodeError) as error:
            self._json(HTTPStatus.BAD_REQUEST, {"error": str(error)})
            return
        except OSError:
            self._json(HTTPStatus.INTERNAL_SERVER_ERROR, {"error": "Settings could not be saved to disk."})
            return
        self._json(HTTPStatus.OK, self.pilot.snapshot())


def make_server(pilot, port):
    origin = f"http://{HOST}:{port}"
    handler = partial(PanelHandler, pilot=pilot, origin=origin, token=token_urlsafe(32))
    return ThreadingHTTPServer((HOST, port), handler), origin
