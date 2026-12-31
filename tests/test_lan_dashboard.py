# Project: STASI
# Date: 2026-12-22
# Author: Vadim K.Riez

from concurrent.futures import Future
from dataclasses import asdict
from datetime import datetime, timedelta
from http.client import HTTPSConnection
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread
import json
import socket
import ssl
import unittest
from unittest.mock import patch

from screentime import APP_NAME
from screentime.dashboard_settings import CONFIG_NAME, DashboardSettings, load_dashboard_settings, password_record
from screentime.dashboard_tls import issue_identity
from screentime.event_log import FOREGROUND_EVENTS_NAME, EventLog
from screentime.lan_dashboard import Credentials, ParentServer
from screentime.model import default_schedule
from screentime.parent_controls import ParentMailbox
from screentime.storage import write_json


class ParentDashboardTests(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(TemporaryDirectory()))
        loopback = "192.168.1.50"
        self.password = "Only-parents-use-this"
        self.settings = DashboardSettings(True, loopback, *password_record(self.password), "aa00000000000000", 0)
        identity = issue_identity(loopback)
        for path, contents in zip(self.settings.identity_paths(root), (
            identity.root_pem, identity.server_pem, identity.private_key_pem,
        )):
            path.write_bytes(contents)
        self.context = ssl.create_default_context(cadata=identity.root_pem.decode("ascii"))
        self.mailbox = ParentMailbox()
        self.mailbox.snapshot = {"remaining": 600}
        self.mailbox.report = lambda days: {"requested_days": days}
        self.config = root / CONFIG_NAME
        write_json(self.config, self.settings.payload())
        self.server = ParentServer(self.settings, root, self.mailbox, ["UTC"], bind_and_activate=False)
        self.addCleanup(self.server.server_close)

    def exchange(self, path, payload=None, *, cookie=None, origin=None, raw=False):
        server_socket, client_socket = socket.socketpair()
        client_socket.settimeout(8)
        self.server.process_request(server_socket, (self.settings.address, 8443))
        client = HTTPSConnection(self.settings.address, 8443, context=self.context, timeout=8)
        try:
            client.sock = self.context.wrap_socket(client_socket, server_hostname=self.settings.address)
            headers = {"Cookie": cookie} if cookie else {}
            if payload is not None:
                headers.update({"Origin": origin or self.server.origin, "Content-Type": "application/json"})
            client.request("GET" if payload is None else "POST", path,
                           body=json.dumps(payload) if payload is not None else None, headers=headers)
            response = client.getresponse()
            body = response.read()
            return response.status, response.getheader("Set-Cookie"), body.decode() if raw else json.loads(body)
        finally:
            client.close()
            client_socket.close()

    def test_parent_page_displays_release_and_kill_switch_countdown(self):
        status, _, page = self.exchange("/", raw=True)
        self.assertEqual(status, 200)
        self.assertRegex(APP_NAME, r"^STASI v\d+(?:\.\d+)+$")
        self.assertNotIn("S.T.A.S.I", page)
        self.assertIn(f"<title>{APP_NAME}</title>", page)
        self.assertIn(f'<p class="name">{APP_NAME}</p>', page)
        self.assertIn('data-save-seconds="25"', page)
        self.assertNotIn("Clear logs", page)

    def test_only_signed_in_parent_can_see_requests_and_decide_by_id(self):
        item = {"id": "a" * 32, "minutes": 15}
        self.mailbox.snapshot["time_request"] = item
        self.assertNotIn("time_request", self.exchange("/api/status")[2])
        _, cookie, _ = self.exchange("/api/login", {"password": self.password})
        token = cookie.split(";", 1)[0]
        self.assertEqual(self.exchange("/api/status", cookie=token)[2]["time_request"], item)
        for decision in ("approve", "decline"):
            command = {"action": decision, "value": item["id"]}
            self.assertEqual(self.exchange("/api/action", command)[0], 401)
            for bad in (15, "15", item, None, "A" * 32):
                self.assertEqual(self.exchange("/api/action", command | {"value": bad}, cookie=token)[0], 400)
            self.assertTrue(self.mailbox.pending.empty())
            def respond():
                name, value, future = self.mailbox.pending.get(timeout=3)
                future.set_result(name + value)
            worker = Thread(target=respond)
            worker.start()
            result = self.exchange("/api/action", command, cookie=token)
            worker.join(timeout=3)
            self.assertEqual(result[2]["message"], decision + item["id"])

    def test_four_dashboard_sessions_see_one_request_and_polling_cannot_renew_them(self):
        item = {"id": "b" * 32, "minutes": 10, "seconds_left": 900}
        with patch("screentime.lan_dashboard.time.monotonic", return_value=100) as clock:
            cookies = [self.exchange("/api/login", {"password": self.password})[1].split(";", 1)[0]
                       for _ in range(4)]
            self.assertEqual(len(set(cookies)), 4)
            self.mailbox.snapshot["time_request"] = item
            clock.return_value = 690
            for token in cookies:
                self.assertEqual(self.exchange("/api/status", cookie=token)[2]["time_request"], item)
            self.exchange("/api/touch", {}, cookie=cookies[0])
            clock.return_value = 700
            for token in cookies[1:]:
                code, _, reply = self.exchange("/api/status", cookie=token)
                self.assertEqual(code, 401)
                self.assertNotIn("time_request", reply)
            self.assertEqual(self.exchange("/api/status", cookie=cookies[0])[2]["time_request"], item)
            self.mailbox.snapshot["time_request"] = None
            self.assertIsNone(self.exchange("/api/status", cookie=cookies[0])[2]["time_request"])

    def test_https_sign_in_and_authenticated_controls(self):
        self.assertEqual(self.exchange("/api/status")[0], 401)
        self.assertEqual(self.exchange("/api/login", {"password": "wrong"})[0], 403)
        status, cookie, _ = self.exchange("/api/login", {"password": self.password})
        self.assertEqual(status, 200)
        self.assertIn("HttpOnly", cookie)
        self.assertIn("SameSite=Strict", cookie)
        token = cookie.split(";", 1)[0]
        self.assertEqual(self.exchange("/api/status", cookie=token)[2]["remaining"], 600)

        action = {"action": "adjust", "value": 5}
        self.assertEqual(self.exchange("/api/action", action, cookie=token, origin="https://elsewhere.test")[0], 403)
        self.assertEqual(self.exchange("/api/action", action)[0], 401)
        self.assertEqual(self.exchange("/api/action", action | {"value": True}, cookie=token)[0], 400)
        self.assertTrue(self.mailbox.pending.empty())

        def respond():
            name, value, reply = self.mailbox.pending.get(timeout=3)
            self.assertEqual((name, value), ("adjust", 5))
            reply.set_result("Allowance updated.")

        worker = Thread(target=respond)
        worker.start()
        self.assertEqual(self.exchange("/api/action", action, cookie=token)[2]["message"], "Allowance updated.")
        worker.join(timeout=3)
        self.assertEqual(self.exchange("/api/logout", {}, cookie=token)[0], 200)
        self.assertEqual(self.exchange("/api/status", cookie=token)[0], 401)

    def test_minute_limits_enforced_on_authenticated_requests(self):
        _, cookie, _ = self.exchange("/api/login", {"password": self.password})
        token = cookie.split(";", 1)[0]

        def payload(action, value):
            if action == "schedule":
                days = [asdict(day) for day in default_schedule()]
                days[-1]["allowance"] = value
                value = {"zone": "UTC", "schedule": days}
            return {"action": action, "value": value}

        invalid = ["15", "15.0", 1.5, True, False, None, "", "1e2", -1441, 1441]
        for action, extra in (("adjust", [0]), ("restore", [-1, 0, 121]), ("schedule", [-1])):
            for value in invalid + extra:
                with self.subTest(action=action, value=value):
                    code, _, _ = self.exchange("/api/action", payload(action, value), cookie=token)
                    self.assertEqual(code, 400)
                    self.assertTrue(self.mailbox.pending.empty())

        accepted = []
        def respond():
            name, value, reply = self.mailbox.pending.get(timeout=3)
            accepted.append((name, value[0][-1].allowance if name == "schedule" else value))
            reply.set_result("OK")

        for action, values in (("adjust", [-1440, -1, 1, 1440]), ("restore", [1, 120]), ("schedule", [0, 1440])):
            for value in values:
                with self.subTest(action=action, value=value):
                    worker = Thread(target=respond)
                    worker.start()
                    code, _, _ = self.exchange("/api/action", payload(action, value), cookie=token)
                    worker.join(timeout=3)
                    self.assertEqual(code, 200)
                    self.assertEqual(accepted[-1], (action, value))

    def test_event_log_includes_app_changes_and_current_admin_errors_only_after_sign_in(self):
        now = datetime.now()
        self.server.events.write(now, "Weekly schedule started.")
        apps = EventLog(self.server.events.path.with_name(FOREGROUND_EVENTS_NAME))
        apps.write(now, "Foreground app · RobloxPlayerBeta.exe")
        self.server.admin_errors.write(now.replace(day=1) - timedelta(days=1), "Previous month's Admin error.")
        self.assertEqual(self.exchange("/api/events")[0], 401)
        status, cookie, _ = self.exchange("/api/login", {"password": self.password})
        self.assertEqual(status, 200)
        token = cookie.split(";", 1)[0]
        result = self.exchange("/api/events", cookie=token)[2]
        self.assertEqual(result["filename"], f"screen-time-log-{now:%Y-%m-%d}.txt")
        events = result["events"]
        self.assertIn("Weekly schedule started.", events)
        self.assertIn(f"{now:%Y-%m-%d %H:%M:%S}  Foreground app · RobloxPlayerBeta.exe", events)
        self.assertNotIn("Previous month's Admin error.", events)

        self.server.admin_errors.write(now, "Start weekly schedule failed. PermissionError [WinError 5] (status.json)")
        events = self.exchange("/api/events", cookie=token)[2]["events"]
        self.assertIn("Admin app errors", events)
        self.assertIn("PermissionError [WinError 5] (status.json)", events)

    def test_password_change_requires_current_password_and_revokes_other_sessions(self):
        _, cookie, _ = self.exchange("/api/login", {"password": self.password})
        _, other, _ = self.exchange("/api/login", {"password": self.password})
        token, other = (value.split(";", 1)[0] for value in (cookie, other))
        secret = "New-long-parent-password"
        self.assertEqual(self.exchange("/api/password", {"current": "wrong", "new": secret}, cookie=token)[0], 403)
        self.assertEqual(self.exchange("/api/password", {"current": self.password, "new": secret}, cookie=token)[0], 200)
        self.assertEqual(self.exchange("/api/status", cookie=other)[0], 401)
        self.assertEqual(self.exchange("/api/status", cookie=token)[0], 200)
        self.assertNotIn(secret, self.config.read_text())
        saved = load_dashboard_settings(self.config)
        self.assertEqual(saved.identity, self.settings.identity)
        self.assertTrue(saved.check_password(secret))
        self.assertFalse(saved.check_password(self.password))
        self.assertEqual(self.exchange("/api/stats?days=14", cookie=token)[2]["requested_days"], 14)

    def test_passive_status_does_not_extend_the_ten_minute_timeout(self):
        credentials = Credentials(self.settings)
        with patch("screentime.lan_dashboard.time.monotonic", return_value=100) as clock:
            token = credentials.open()
            clock.return_value = 650
            self.assertTrue(credentials.valid(token))
            clock.return_value = 700
            self.assertFalse(credentials.valid(token))
            token = credentials.open()
            clock.return_value = 1250
            self.assertTrue(credentials.valid(token, touch=True))
            clock.return_value = 1300
            self.assertTrue(credentials.valid(token))

    def test_mailbox_cannot_execute_a_canceled_request(self):
        waiting = Future()
        waiting.cancel()
        self.mailbox.pending.put_nowait(("stop", None, waiting))
        self.assertEqual(list(self.mailbox.requests()), [])
