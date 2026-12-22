# Project: STASI
# Date: 2026-12-22
# Author: Vadim K.Riez

"""Password-protected HTTPS parent controls for one PC."""
from collections import deque
from dataclasses import replace
from datetime import datetime
from http import HTTPStatus
from http.cookies import CookieError, SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from secrets import token_urlsafe
from threading import BoundedSemaphore, RLock, Thread
import json
import ssl
import sqlite3
import time

from . import APP_NAME
from .dashboard_settings import CONFIG_NAME, PORT, lan_address, load_dashboard_settings, password_record
from .enforcement import KILL_SWITCH_WARNING
from .event_log import ADMIN_ERRORS_NAME, SERVICE_EVENTS_NAME, EventLog, combined_events, export_log_name
from .storage import write_json

ASSETS = Path(__file__).with_name("assets")
PUBLIC_FILES = {
    "/": ("parent.html", "text/html; charset=utf-8"),
    "/parent.css": ("parent.css", "text/css; charset=utf-8"),
    "/parent.js": ("parent.js", "text/javascript; charset=utf-8"),
    "/logo.png": ("logo.png", "image/png"),
    "/splash.json": ("splash.json", "application/json"),
}
COOKIE = "__Host-ScreenTimeParent"
SESSION_SECONDS = 10 * 60


class Credentials:
    def __init__(self, settings):
        self.settings = settings
        self.lock = RLock()
        self.sessions = {}
        self.failures = deque()

    def verify(self, password):
        with self.lock:
            now = time.monotonic()
            while self.failures and self.failures[0] <= now - 60:
                self.failures.popleft()
            if len(self.failures) >= 8:
                return HTTPStatus.TOO_MANY_REQUESTS
            if self.settings.check_password(password):
                return HTTPStatus.OK
            self.failures.append(now)
            return HTTPStatus.UNAUTHORIZED

    def open(self):
        with self.lock:
            now = time.monotonic()
            self.sessions = {token: expires for token, expires in self.sessions.items() if expires > now}
            if len(self.sessions) >= 16:
                self.sessions.pop(next(iter(self.sessions)))
            token = token_urlsafe(32)
            self.sessions[token] = now + SESSION_SECONDS
            return token

    def valid(self, token, *, touch=False):
        with self.lock:
            now = time.monotonic()
            if self.sessions.get(token, 0) <= now:
                return False
            if touch:
                self.sessions[token] = now + SESSION_SECONDS
            return True

    def close(self, token):
        with self.lock:
            self.sessions.pop(token, None)

    def replace_settings(self, settings):
        with self.lock:
            if self.settings != settings:
                self.settings = settings
                self.sessions.clear()

    def change_password(self, path, token, current, new):
        with self.lock:
            if not self.valid(token):
                return HTTPStatus.UNAUTHORIZED
            verified = self.verify(current)
            if verified != HTTPStatus.OK:
                return HTTPStatus.FORBIDDEN if verified == HTTPStatus.UNAUTHORIZED else verified
            salt, verifier = password_record(new)
            if load_dashboard_settings(path) != self.settings:
                raise ValueError("Dashboard settings changed. Sign in again before changing the password.")
            settings = replace(self.settings, salt=salt, verifier=verifier)
            write_json(path, settings.payload(), retry_replace=True)
            self.settings = settings
            self.sessions = {token: time.monotonic() + SESSION_SECONDS}
            return HTTPStatus.OK


class ParentHandler(BaseHTTPRequestHandler):
    server_version = "ScreenTime"
    sys_version = ""

    def log_message(self, format, *args):
        pass

    def _send(self, status, body, kind, *, cookie=None):
        self.send_response(status)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("Connection", "close")
        self.send_header("Content-Security-Policy",
                         "default-src 'none'; script-src 'self'; style-src 'self'; connect-src 'self'; img-src 'self'; "
                         "base-uri 'none'; frame-ancestors 'none'; form-action 'self'")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Referrer-Policy", "no-referrer")
        if cookie is not None:
            value, max_age = cookie
            age = "" if max_age is None else f"; Max-Age={max_age}"
            self.send_header("Set-Cookie", f"{COOKIE}={value}{age}; Secure; HttpOnly; SameSite=Strict; Path=/")
        self.end_headers()
        self.wfile.write(body)
        self.close_connection = True

    def _json(self, status, data, *, cookie=None):
        self._send(status, json.dumps(data, allow_nan=False).encode(), "application/json; charset=utf-8", cookie=cookie)

    def _error(self, status, message):
        self._json(status, {"error": message})

    def _valid_host(self):
        if self.headers.get_all("Host") == [self.server.host_header]:
            return True
        self._error(HTTPStatus.FORBIDDEN, "Open the HTTPS address shown in Admin.")
        return False

    def _token(self):
        try:
            value = SimpleCookie(self.headers.get("Cookie", "")).get(COOKIE)
        except CookieError:
            return ""
        return value.value if value else ""

    def _require_session(self, *, touch=False):
        if self.server.credentials.valid(self._token(), touch=touch):
            return True
        self._error(HTTPStatus.UNAUTHORIZED, "Sign in with the parent password.")
        return False

    def do_GET(self):
        if not self._valid_host():
            return
        asset = PUBLIC_FILES.get(self.path)
        if asset:
            name, kind = asset
            body = (ASSETS / name).read_bytes()
            if name == "parent.html":
                body = body.replace(b"{{APP_NAME}}", APP_NAME.encode())
                body = body.replace(b"{{KILL_SWITCH_WARNING}}", str(KILL_SWITCH_WARNING).encode())
            self._send(HTTPStatus.OK, body, kind)
        elif self.path in ("/api/status", "/api/events") or self.path.startswith("/api/stats?days="):
            if not self._require_session():
                return
            if self.path == "/api/status":
                status = self.server.mailbox.snapshot | {"zones": self.server.zones}
                self._json(HTTPStatus.OK, status)
            elif self.path == "/api/events":
                today = datetime.now()
                events = combined_events(self.server.events, self.server.admin_errors, today)
                self._json(HTTPStatus.OK, {"events": events, "filename": export_log_name(today)})
            else:
                days = self.path.removeprefix("/api/stats?days=")
                if days not in ("3", "7", "14", "30"):
                    self._error(HTTPStatus.BAD_REQUEST, "Choose 3, 7, 14, or 30 days.")
                    return
                try:
                    result = self.server.mailbox.report(int(days))
                except (OSError, ValueError, sqlite3.Error):
                    self._error(HTTPStatus.SERVICE_UNAVAILABLE, "Statistics are temporarily unavailable.")
                else:
                    self._json(HTTPStatus.OK, result)
        else:
            self._error(HTTPStatus.NOT_FOUND, "Page not found.")

    def _read_json(self):
        lengths = self.headers.get_all("Content-Length", [])
        if (self.headers.get("Transfer-Encoding") or len(lengths) != 1
                or not lengths[0].isascii() or not lengths[0].isdigit()
                or self.headers.get_content_type() != "application/json"):
            raise ValueError("Invalid request body.")
        length = int(lengths[0])
        if not 2 <= length <= 16384:
            raise ValueError("Invalid request size.")
        body = json.loads(self.rfile.read(length))
        if not isinstance(body, dict):
            raise ValueError("Invalid request body.")
        return body

    def _check_password(self, password):
        result = self.server.credentials.verify(password)
        if result == HTTPStatus.OK:
            return True
        message = "Too many attempts. Try again in a minute." if result == HTTPStatus.TOO_MANY_REQUESTS else "Incorrect parent password."
        self._error(HTTPStatus.FORBIDDEN if result == HTTPStatus.UNAUTHORIZED else result, message)
        return False

    def do_POST(self):
        if not self._valid_host():
            return
        if self.headers.get_all("Origin") != [self.server.origin]:
            self._error(HTTPStatus.FORBIDDEN, "Open the dashboard directly before using its parent controls.")
            return
        if self.path not in ("/api/login", "/api/logout", "/api/action", "/api/touch", "/api/password"):
            self._error(HTTPStatus.NOT_FOUND, "Page not found.")
            return
        if self.path != "/api/login" and not self._require_session(touch=self.path in ("/api/action", "/api/touch")):
            return
        try:
            payload = self._read_json()
            if self.path == "/api/login":
                if self._check_password(payload.get("password")):
                    self.server.credentials.close(self._token())
                    token = self.server.credentials.open()
                    self._json(HTTPStatus.OK, {"message": "Signed in."}, cookie=(token, None))
            elif self.path == "/api/logout":
                self.server.credentials.close(self._token())
                self._json(HTTPStatus.OK, {"message": "Signed out."}, cookie=("", 0))
            elif self.path == "/api/touch":
                self._json(HTTPStatus.OK, {})
            elif self.path == "/api/password":
                result = self.server.credentials.change_password(
                    self.server.config, self._token(), payload.get("current"), payload.get("new"),
                )
                messages = {
                    HTTPStatus.OK: "Password changed. Other sessions were signed out.",
                    HTTPStatus.UNAUTHORIZED: "Sign in again.",
                    HTTPStatus.FORBIDDEN: "Incorrect current password.",
                    HTTPStatus.TOO_MANY_REQUESTS: "Too many attempts. Try again in a minute.",
                }
                if result == HTTPStatus.OK:
                    self._json(result, {"message": messages[result]})
                else:
                    self._error(result, messages[result])
            else:
                result = self.server.mailbox.submit(payload.get("action"), payload.get("value"))
                self._json(HTTPStatus.OK, {"message": result})
        except (ValueError, TypeError, RecursionError) as error:
            self._error(HTTPStatus.BAD_REQUEST, str(error) if isinstance(error, ValueError) else "Invalid request.")
        except TimeoutError as error:
            self._error(HTTPStatus.SERVICE_UNAVAILABLE, str(error))
        except OSError:
            self._error(HTTPStatus.SERVICE_UNAVAILABLE, "Windows could not complete this action. Check the local Admin panel.")


class ParentServer(ThreadingHTTPServer):
    request_queue_size = 12
    block_on_close = False

    def __init__(self, settings, folder, mailbox, zones, *, port=PORT, bind_and_activate=True):
        self.credentials = Credentials(settings)
        self.mailbox = mailbox
        self.zones = zones
        self.events = EventLog(Path(folder) / SERVICE_EVENTS_NAME)
        self.admin_errors = EventLog(Path(folder) / ADMIN_ERRORS_NAME)
        self.config = Path(folder) / CONFIG_NAME
        self.slots = BoundedSemaphore(12)
        self.tls = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        self.tls.minimum_version = ssl.TLSVersion.TLSv1_2
        _, certificate, key = settings.identity_paths(folder)
        self.tls.load_cert_chain(certificate, key)
        super().__init__((settings.address, port), ParentHandler, bind_and_activate=bind_and_activate)
        bound_port = self.server_port if bind_and_activate else port
        self.host_header = f"{settings.address}:{bound_port}"
        self.origin = f"https://{self.host_header}"

    def verify_request(self, request, client_address):
        try:
            lan_address(client_address[0])
        except ValueError:
            return False
        return super().verify_request(request, client_address)

    def process_request(self, request, client_address):
        if not self.slots.acquire(blocking=False):
            self.close_request(request)
            return
        try:
            super().process_request(request, client_address)
        except BaseException:
            self.slots.release()
            raise

    def process_request_thread(self, request, client_address):
        try:
            request.settimeout(3)
            connection = self.tls.wrap_socket(request, server_side=True)
            super().process_request_thread(connection, client_address)
        except OSError:
            request.close()
        finally:
            self.slots.release()


class RunningDashboard:
    def __init__(self, settings, folder, mailbox, zones):
        self.server = ParentServer(settings, folder, mailbox, zones)
        self.thread = Thread(target=self.server.serve_forever, kwargs={"poll_interval": 0.15}, daemon=True)
        self.thread.start()

    def close(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join()
