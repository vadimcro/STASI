# Project: STASI
# Date: 2026-12-22
# Author: Vadim K.Riez

from dataclasses import asdict
from datetime import datetime, timedelta, timezone
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
import json
import os
import sys
import unittest
from unittest.mock import DEFAULT, patch

from screentime.dashboard import PanelHandler
from screentime.model import DAYS, ISRAEL_ZONE, Day, Meter, Notice, Signals, default_schedule, parse_schedule, weekday_order
from screentime.development import Pilot
from screentime.runtime import Overlay
from screentime.storage import read_state, read_weekly_settings, write_json, write_state, write_weekly_settings

MONDAY = datetime(2026, 12, 14, 8)
DATE = MONDAY.date().isoformat()


def signal(now, **overrides):
    values = dict(foreground="game.exe", window=1, pid=42, keyboard_at=now, mouse_at=now, gpu=3.0)
    return Signals(**(values | overrides))


class MeterTests(unittest.TestCase):
    def setUp(self):
        self.meter = Meter(default_schedule())

    def sample(self, elapsed, signals=None):
        return self.meter.sample(MONDAY + timedelta(seconds=elapsed), elapsed, signals or signal(elapsed))

    def test_an_input_device_and_gpu_are_required(self):
        for missing in ({"keyboard_at": None, "mouse_at": None}, {"gpu": 0}, {"gpu": None}):
            with self.subTest(missing=missing):
                self.meter = Meter(default_schedule())
                self.sample(0, signal(0, **missing))
                reading = self.sample(1, signal(1, **missing))
                self.assertEqual(reading.used, 0)
                self.assertNotEqual(reading.state, "active")

    def test_keyboard_only_and_mouse_only_each_count_with_gpu(self):
        for unused in ("keyboard_at", "mouse_at"):
            with self.subTest(unused=unused):
                self.meter = Meter(default_schedule())
                self.sample(0, signal(0, **{unused: None}))
                reading = self.sample(1, signal(1, **{unused: None}))
                self.assertEqual(reading.state, "active")
                self.assertEqual(reading.used, 1)

    def test_recent_input_without_foreground_gpu_reports_why_usage_is_paused(self):
        self.sample(0, signal(0, foreground="firefox.exe", gpu=0))
        reading = self.sample(1, signal(1, foreground="firefox.exe", gpu=0))
        self.assertEqual(reading.state, "gpu_idle")
        self.assertTrue(reading.keyboard_recent)
        self.assertTrue(reading.mouse_recent)
        self.assertEqual(reading.used, 0)

    def test_idle_and_resume_preserve_remaining_time(self):
        self.sample(5)
        active = self.sample(6)
        self.assertEqual(active.used, 1)
        idle = self.sample(36, signal(36, keyboard_at=6, mouse_at=6))
        self.assertEqual(idle.state, "afk")
        self.assertEqual(idle.remaining, active.remaining)
        self.assertEqual(self.sample(37).used, 1)
        self.assertEqual(self.sample(38).used, 2)

    def test_idle_with_no_recent_input_is_afk_with_or_without_a_gpu_reading(self):
        for gpu in (3, None):
            with self.subTest(gpu=gpu):
                idle = self.sample(31, signal(31, keyboard_at=None, mouse_at=0, gpu=gpu))
                self.assertEqual(idle.state, "afk")
                self.assertEqual(idle.used, 0)

    def test_week_order_rotates_only_for_israel(self):
        self.assertEqual(tuple(DAYS[index] for index in weekday_order(ISRAEL_ZONE)), (DAYS[6], *DAYS[:6]))
        for zone in ("UTC", "Pacific Standard Time", "India Standard Time"):
            self.assertEqual(tuple(DAYS[index] for index in weekday_order(zone)), DAYS)

    def test_sleep_gap_and_window_change_do_not_bill_elapsed_gap(self):
        self.sample(0)
        self.assertEqual(self.sample(500).used, 0)
        self.assertEqual(self.sample(501, signal(501, window=2)).used, 0)
        self.assertEqual(self.sample(502, signal(502, window=2)).used, 1)

    def test_exempt_player_and_missing_sensor_do_not_charge(self):
        self.sample(0, signal(0, exempt=True))
        self.assertEqual(self.sample(1, signal(1, exempt=True)).state, "exempt")
        self.assertEqual(self.sample(2, signal(2, gpu=None)).state, "signal_unavailable")
        self.assertEqual(self.sample(3).used, 0)

    def test_curfew_overrides_daily_allowance_and_resets_next_day(self):
        self.meter.usage[DATE] = 60
        self.assertEqual(self.sample(-1).state, "outside_hours")
        curfew = self.sample(13 * 3600)
        self.assertEqual(curfew.state, "outside_hours")
        self.assertEqual(curfew.remaining, 7140)
        self.assertEqual(curfew.notice.title, "Allowed hours have ended")
        tomorrow = self.sample(86400)
        self.assertEqual(tomorrow.used, 0)
        self.assertEqual(tomorrow.remaining, 7200)

    def test_warning_thresholds_fire_once_and_show_for_twelve_and_a_half_seconds(self):
        ten = self.sample(13 * 3600 - 600)
        self.assertEqual(ten.notice.title, "10:00 until allowed hours end")
        self.assertEqual(ten.notice.seconds, 12.5)
        self.assertIsNone(self.sample(13 * 3600 - 599).notice)
        five = self.sample(13 * 3600 - 300)
        self.assertEqual(five.notice.title, "5:00 until allowed hours end")
        self.assertEqual(five.notice.seconds, 12.5)
        self.assertIsNone(self.sample(13 * 3600 - 299).notice)
        self.assertEqual(self.sample(13 * 3600 - 120).notice.seconds, 12.5)
        self.assertIsNone(self.sample(13 * 3600 - 119).notice)

    def test_midnight_curfew_warns_at_the_day_boundary(self):
        schedule = list(default_schedule())
        schedule[0] = Day(480, 1440, 120, "sign_out")
        self.meter = Meter(tuple(schedule))
        self.sample(16 * 3600 - 1)
        at_midnight = self.sample(16 * 3600)
        self.assertEqual(at_midnight.state, "outside_hours")
        self.assertEqual(at_midnight.notice.title, "Allowed hours have ended")

    def test_allowance_warnings_use_active_remaining_time(self):
        self.meter.usage[DATE] = 6600
        self.assertEqual(self.sample(0).notice.title, "10:00 of active time left")
        self.meter.usage[DATE] = 7080
        self.assertEqual(self.sample(10).notice.title, "2:00 of active time left")

    def test_allowance_expiration_follows_selected_save_grace(self):
        for mode, sticky, seconds in (
            ("network_only", True, 300), ("network_then_sign_out", True, 300), ("sign_out", False, 12.5)
        ):
            with self.subTest(mode=mode):
                schedule = (Day(480, 1260, 1, mode),) * 7
                self.meter = Meter(schedule, {DATE: 59})
                self.sample(0)
                final = self.sample(1)
                self.assertEqual(final.state, "allowance_used")
                self.assertEqual(final.notice.until_closed, sticky)
                self.assertEqual(final.notice.seconds, seconds)
                self.assertIsNone(self.sample(2).notice)

    def test_schedule_edits_preserve_used_budget(self):
        self.meter.usage[DATE] = 600
        self.meter.update_schedule((Day(480, 1260, 30, "sign_out"),) * 7)
        self.assertEqual(self.sample(0).remaining, 1200)

    def test_schedule_validation_distinguishes_bool_from_minutes(self):
        payload = [asdict(day) for day in default_schedule()]
        payload[0]["allowance"] = True
        with self.assertRaises(ValueError):
            parse_schedule(payload)


class StorageTests(unittest.TestCase):
    def test_status_replacement_retries_windows_access_denied(self):
        error = PermissionError("Windows denied replacement while the status file was open.")
        error.winerror = 5
        with TemporaryDirectory() as folder:
            path = Path(folder) / "status.json"
            write_json(path, {"stage": "stopped"})
            with patch("screentime.storage.os.replace", wraps=os.replace, side_effect=[error, DEFAULT]) as replace:
                write_json(path, {"stage": "starting"}, retry_replace=True)
            self.assertEqual(replace.call_count, 2)
            self.assertEqual(json.loads(path.read_text()), {"stage": "starting"})
            self.assertEqual(list(path.parent.iterdir()), [path])

    def test_status_replacement_keeps_previous_snapshot_if_windows_refuses_every_attempt(self):
        error = PermissionError("Windows denied replacement.")
        error.winerror = 5
        with TemporaryDirectory() as folder:
            path = Path(folder) / "status.json"
            write_json(path, {"stage": "stopped"})
            with patch("screentime.storage.os.replace", side_effect=error) as replace, patch(
                "screentime.storage.time.sleep"
            ):
                with self.assertRaises(PermissionError):
                    write_json(path, {"stage": "starting"}, retry_replace=True)
            self.assertEqual(replace.call_count, 5)
            self.assertEqual(json.loads(path.read_text()), {"stage": "stopped"})
            self.assertEqual(list(path.parent.iterdir()), [path])

    def test_usage_and_schedule_survive_clean_restart(self):
        with TemporaryDirectory() as folder:
            path = Path(folder) / "nested" / "state.json"
            schedule = (Day(480, 1260, 21, "sign_out"),) * 7
            write_state(path, schedule, {DATE: 60.25})
            self.assertEqual(read_state(path), (schedule, {DATE: 60.25}))
            self.assertEqual(list(path.parent.iterdir()), [path])

    def test_saving_weekly_settings_does_not_create_or_reset_usage(self):
        with TemporaryDirectory() as temp:
            settings = Path(temp) / "weekly-settings.json"
            usage = Path(temp) / "weekly.json"
            updated = (Day(480, 1260, 30, "network_only"),) * 7
            self.assertIsNone(read_weekly_settings(settings, "child"))
            write_weekly_settings(settings, "child", updated, "UTC")
            self.assertFalse(usage.exists())
            self.assertEqual(read_weekly_settings(settings, "child"), (updated, "UTC"))
            self.assertIsNone(read_weekly_settings(settings, "other child"))
            write_state(usage, default_schedule(), {DATE: 60.25})
            write_weekly_settings(settings, "child", updated, ISRAEL_ZONE)
            self.assertEqual(read_state(usage), (default_schedule(), {DATE: 60.25}))


class RecordingDesktop:
    def __init__(self):
        self.open = {(1, 42)}
        self.shown = None

    def show(self, notice, window):
        self.shown = notice

    def hide(self):
        self.shown = None

    def alive(self, window, pid):
        return (window, pid) in self.open


class OverlayTests(unittest.TestCase):
    def test_timed_and_sticky_warnings_respect_deadlines(self):
        desktop = RecordingDesktop()
        overlay = Overlay(desktop)
        preview = Notice("Preview", "A timed warning", 10)
        overlay.show(preview, 0, signal(0), "active")
        overlay.tick(9.9, "active")
        self.assertEqual(desktop.shown, preview)
        overlay.tick(10, "active")
        self.assertIsNone(desktop.shown)
        expiry = Notice("Time up", "Please exit", 300, True)
        overlay.show(expiry, 20, signal(20), "allowance_used")
        overlay.show(preview, 30, signal(30, window=2), "allowance_used")
        self.assertEqual(desktop.shown, expiry)
        overlay.tick(319.9, "allowance_used")
        self.assertEqual(desktop.shown, expiry)
        overlay.tick(320, "allowance_used")
        self.assertIsNone(desktop.shown)

    def test_sticky_warning_clears_when_original_window_closes(self):
        desktop = RecordingDesktop()
        overlay = Overlay(desktop)
        overlay.show(Notice("Time up", "Please exit", 300, True), 0, signal(0), "allowance_used")
        desktop.open.clear()
        desktop.open.add((2, 42))
        overlay.tick(1, "allowance_used")
        self.assertIsNone(desktop.shown)


class DummyConnection:
    def __init__(self, request):
        self.incoming = BytesIO(request)
        self.data = bytearray()

    def settimeout(self, timeout):
        pass

    def makefile(self, mode, *args):
        if mode == "rb":
            return self.incoming
        raise AssertionError(mode)

    def sendall(self, data):
        self.data.extend(data)


class PanelTests(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.pilot = Pilot(Path(directory.name) / "state.json")

    def send(self, path, method="GET", host="127.0.0.1:8765", post_token=None, payload=None):
        body = b"" if payload is None else json.dumps(payload).encode()
        headers = f"{method} {path} HTTP/1.1\r\nHost: {host}\r\n"
        if post_token is not None:
            headers += f"Origin: http://127.0.0.1:8765\r\nX-Panel-Token: {post_token}\r\n"
        if body:
            headers += f"Content-Type: application/json\r\nContent-Length: {len(body)}\r\n"
        connection = DummyConnection((headers + "\r\n").encode() + body)
        PanelHandler(connection, ("127.0.0.1", 9876), None, pilot=self.pilot,
                     origin="http://127.0.0.1:8765", token="test")
        header, body = bytes(connection.data).split(b"\r\n\r\n", maxsplit=1)
        return header, body

    def test_panel_assets_and_host_validation(self):
        header, page = self.send("/")
        self.assertIn(b"200 OK", header)
        self.assertIn(b"frame-ancestors 'none'", header)
        self.assertIn(b'name="panel-token" content="test"', page)
        self.assertIn(b"200 OK", self.send("/panel.js")[0])
        self.assertIn(b"403 Forbidden", self.send("/api/state", host="other-host")[0])

    def test_panel_can_store_schedule_and_preview_warning(self):
        payload = [asdict(day) for day in default_schedule()]
        payload[0]["allowance"] = 42
        failure = self.send("/api/schedule", "POST", payload=payload)[0]
        self.assertIn(b"403 Forbidden", failure)
        stored = self.send("/api/schedule", "POST", post_token="test", payload=payload)[0]
        self.assertIn(b"200 OK", stored)
        self.assertEqual(read_state(self.pilot.path)[0][0].allowance, 42)
        self.assertIn(b"200 OK", self.send("/api/preview", "POST", post_token="test", payload={})[0])
        self.assertTrue(self.pilot.take_preview())


@unittest.skipUnless(sys.platform == "win32", "Win32 DLLs are available on Windows")
class WindowsBindings(unittest.TestCase):
    def test_ctypes_bindings_load(self):
        from ctypes import sizeof
        from screentime.windows import Gpu, RawMouse, process_name
        from os import getpid

        self.assertEqual(sizeof(RawMouse), 24)
        self.assertEqual(process_name(getpid()).lower(), Path(sys.executable).name.lower())
        gpu = Gpu()
        try:
            result = gpu.collect(getpid())
            self.assertTrue(result is None or result >= 0)
        finally:
            gpu.close()

    def test_service_bindings_match_the_x64_struct_layout(self):
        from ctypes import sizeof
        from screentime.clock_windows import DynamicZone, ScheduleClock, windows_time_zones
        from screentime.filter_windows import Condition, Filter, Session, SubLayer
        from screentime.session_windows import Startup

        for structure, expected in ((Condition, 40), (Filter, 200), (Session, 72),
                                    (SubLayer, 72), (Startup, 104), (DynamicZone, 432)):
            self.assertEqual(sizeof(structure), expected, structure.__name__)
        expected = datetime.now(timezone.utc).replace(tzinfo=None)
        self.assertLess(abs((ScheduleClock("UTC").now() - expected).total_seconds()), 5)
        self.assertTrue({"UTC", ISRAEL_ZONE}.issubset({zone.key for zone in windows_time_zones()}))
        # Jerusalem's spring transition skips an hour locally. The two
        # UTC samples are still only one second apart.
        start = datetime(2026, 3, 27, tzinfo=timezone.utc).timestamp()
        clock = ScheduleClock(ISRAEL_ZONE)
        self.assertEqual(clock.at(start - 1), datetime(2026, 3, 27, 1, 59, 59))
        self.assertEqual(clock.at(start), datetime(2026, 3, 27, 3, 0))
