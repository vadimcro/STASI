# Project: STASI
# Date: 2026-12-22
# Author: Vadim K.Riez

from datetime import datetime, timedelta
from concurrent.futures import Future
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
from types import SimpleNamespace
import json
import unittest
from unittest.mock import Mock, patch

from screentime import service
from screentime.enforcement import KILL_SWITCH_WARNING, OFFLINE_BEFORE_SIGN_OUT, SIGN_OUT_WARNING
from screentime.event_log import EventLog, clear_events, combined_events, describe_error
from screentime.model import Day, Meter, SAVE_GRACE, Signals
from screentime.parent_controls import clear_request_on_stop, read_parent_controls, resume_parent_controls
from screentime.session_agent import _loop, grace_detail
from screentime.staging import ACTIVE_TEST_LIMIT, BLOCK_PERIOD, ActiveTest
from screentime.tray import TrayFeed, child_view
from screentime.storage import read_state, write_json, write_state, write_weekly_settings

WALL = datetime(2026, 12, 15, 12)
SCHEDULE = (Day(0, 1440, 5, "network_only"),) * 7
DATE = WALL.date().isoformat()
CHILD = "S-1-5-21-123-456-789-1001"


class Filter:
    def __init__(self, sid):
        self.active = False

    def start(self):
        self.active = True

    def close(self):
        self.active = False


class ActiveTestCases(unittest.TestCase):
    def test_waiting_test_expires_and_cutoff_timer_does_not_extend(self):
        staging = ActiveTest(1)
        self.assertIsNone(staging.finish(ACTIVE_TEST_LIMIT))
        self.assertEqual(staging.finish(1 + ACTIVE_TEST_LIMIT), "expired")
        staging.blocked(50)
        staging.blocked(80)
        self.assertIsNone(staging.finish(50 + BLOCK_PERIOD - 1))
        self.assertEqual(staging.finish(50 + BLOCK_PERIOD), "complete")

    def test_warning_waits_for_a_child_desktop(self):
        meter = Meter(SCHEDULE)
        absent = meter.sample(WALL, 0, Signals(online=False), notice_ready=False)
        self.assertIsNone(absent.notice)
        present = meter.sample(WALL, 1, Signals(window=11), notice_ready=True)
        self.assertEqual(present.notice.title, "5:00 of active time left")


class SessionAgentTests(unittest.TestCase):
    def test_tray_only_sends_the_selected_minutes_once_and_never_while_locked(self):
        for locked in (False, True):
            desktop = Mock(locked=locked)
            desktop.sample.return_value = Signals(window=11, pid=42)
            desktop.pump.side_effect = [None, None, StopIteration]
            channel = Mock()
            channel.read.return_value = {
                "state": "active", "target": None, "notice": None, "sign_out_deadline": None, "grace_deadline": None,
            }
            tray = TrayFeed()
            tray.view = SimpleNamespace(request_status="")
            tray.ask(15)
            with patch("screentime.session_agent.time.monotonic", side_effect=[10, 11]), patch(
                "screentime.session_agent.time.sleep"
            ), self.assertRaises(StopIteration):
                _loop(channel, desktop, tray)
            first, second = (call.args[0] for call in channel.write.call_args_list)
            self.assertEqual(first.get("request_minutes"), None if locked else 15)
            self.assertNotIn("request_minutes", second)
            self.assertNotIn("action", first)

    def test_sound_toggle_sent_once_and_muting_preserves_visual_notices_and_countdown(self):
        for final in (False, True):
            for enabled in (False, True):
                with self.subTest(final=final, enabled=enabled):
                    desktop = Mock(locked=False)
                    desktop.sample.return_value = Signals(window=11, pid=42)
                    desktop.pump.side_effect = [None, None, StopIteration]
                    channel = Mock()
                    channel.read.return_value = {
                        "state": "active", "target": None,
                        "notice": None if final else {"title": "Save now", "detail": "Warning", "seconds": 12.5},
                        "sign_out_deadline": 36 if final else None, "grace_deadline": None,
                        "tray": {"overlay_sound": enabled},
                    }
                    feed = TrayFeed()
                    feed.view = SimpleNamespace(overlay_sound=not enabled)
                    feed.toggle_sound()
                    with patch.object(feed, "update"), patch("screentime.session_agent.notify") as play, patch(
                        "screentime.session_agent.time.monotonic", side_effect=[10, 11]
                    ), patch("screentime.session_agent.time.sleep"), self.assertRaises(StopIteration):
                        _loop(channel, desktop, feed)
                    first, second = [call.args[0] for call in channel.write.call_args_list]
                    self.assertIs(first["overlay_sound"], enabled)
                    self.assertNotIn("overlay_sound", second)
                    self.assertEqual(second["presented"], "Windows sign-out" if final else "Save now")
                    desktop.show.assert_called_once()
                    self.assertEqual(play.call_count, int(enabled))

    def test_broken_tray_cannot_suppress_a_warning_or_send_a_parent_action(self):
        desktop = Mock(locked=False)
        desktop.sample.return_value = Signals(window=11, pid=42)
        desktop.pump.side_effect = [None, None, StopIteration]
        channel = Mock()
        channel.read.return_value = {
            "state": "active", "target": None, "notice": None, "tray": {"incomplete": True},
            "sign_out_deadline": 35, "sign_out_reason": "parent", "grace_deadline": None,
        }
        tray = TrayFeed()
        with patch("screentime.session_agent.notify"), patch(
            "screentime.session_agent.time.monotonic", side_effect=[10, 11],
        ), patch("screentime.session_agent.time.sleep"):
            with self.assertRaises(StopIteration):
                _loop(channel, desktop, tray)
        self.assertTrue(tray.status.startswith("Unavailable"))
        desktop.show.assert_called_once()
        reply, = channel.write.call_args.args
        self.assertEqual(set(reply), {"signals", "closed", "presented", "checks"})
        self.assertEqual(reply["checks"]["Child tray"], tray.status)
        self.assertEqual(reply["presented"], "A parent ended this session")

    def test_curfew_reason_is_visible_on_the_sign_out_countdown(self):
        desktop = Mock()
        desktop.sample.return_value = Signals(window=11, pid=42)
        desktop.pump.side_effect = [None, None, StopIteration]
        channel = Mock()
        channel.read.return_value = {
            "state": "outside_hours", "target": None, "notice": None,
            "sign_out_deadline": 70.1, "sign_out_reason": "curfew", "grace_deadline": None,
        }
        with patch.dict("sys.modules", {"winsound": Mock()}), patch(
            "screentime.session_agent.time.monotonic", side_effect=[10, 10.1],
        ), patch("screentime.session_agent.time.sleep"):
            with self.assertRaises(StopIteration):
                _loop(channel, desktop)
        notice, _ = desktop.show.call_args.args
        self.assertEqual(notice.title, "Outside allowed hours")
        self.assertEqual(notice.palette, 5)
        self.assertIn("1:00", notice.detail)

    def test_sign_out_warning_stays_red_and_counts_down_in_the_child_desktop(self):
        desktop = Mock()
        desktop.sample.return_value = Signals(window=11, pid=42)
        desktop.pump.side_effect = [None, None, None, None, StopIteration]
        channel = Mock()
        channel.read.return_value = {
            "state": "allowance_used", "target": None, "notice": None,
            "sign_out_deadline": 70.1, "grace_deadline": None,
        }
        sound = Mock()
        with patch.dict("sys.modules", {"winsound": sound}), patch(
            "screentime.session_agent.time.monotonic", side_effect=[10, 10.1, 11.2, 11.3],
        ), patch("screentime.session_agent.time.sleep"):
            with self.assertRaises(StopIteration):
                _loop(channel, desktop)

        desktop.show.assert_called_once()
        notice, window = desktop.show.call_args.args
        self.assertEqual(window, 11)
        self.assertTrue(notice.blocked)
        self.assertIn("1:00", notice.detail)
        changed, = desktop.update_notice.call_args.args
        self.assertTrue(changed.blocked)
        self.assertIn("0:59", changed.detail)
        sound.MessageBeep.assert_called_once()
        self.assertEqual(channel.write.call_args.args[0]["presented"], "Windows sign-out")


class IntegratedTrialCases(unittest.TestCase):
    def setUp(self):
        folder = Path(self.enterContext(TemporaryDirectory()))
        self.config, state, health = (folder / name for name in ("target.json", "state.json", "status.json"))
        self.weekly_state = folder / "weekly.json"
        write_state(state, SCHEDULE, {DATE: 299})
        self.wall = WALL
        self.enterContext(patch.dict("sys.modules", {
            "screentime.clock_windows": SimpleNamespace(ScheduleClock=lambda _: SimpleNamespace(now=lambda: self.wall, at=lambda _: self.wall)),
            "screentime.filter_windows": SimpleNamespace(ConnectionBlock=Filter),
            "screentime.session_windows": SimpleNamespace(session_logon=lambda session, sid: None,
                                                        session_exists=lambda session: True),
        }))
        self.enterContext(patch.multiple(
            service, CONFIG=self.config, STATE=state, WEEKLY_STATE=self.weekly_state,
            HEALTH=health, OVERRIDE=folder / "override.json",
        ))
        self.clock = self.enterContext(patch.object(service.time, "monotonic", return_value=10))
        self.enterContext(patch.object(service.time, "time", side_effect=lambda: WALL.timestamp() + self.clock.return_value))
        self.game = Signals(window=11, pid=42, keyboard_at=10, gpu=4)

    def start(self, *, sign_out=False, stage=True, weekly=None):
        write_json(self.config, {"sid": CHILD, "zone": "Test", "sign_out": sign_out, "weekly": weekly is not None})
        if weekly is not None:
            write_state(self.weekly_state, weekly, {DATE: 299})
        return service.EnforcementService(Event(), stage=stage)

    def frame(self, app, now, signals=None, closed=None, connected=True):
        self.clock.return_value = now
        return app._frame(now, signals or (self.game if connected else Signals(online=False)), closed, connected)

    def test_expiry_then_red_cutoff_on_close(self):
        app = self.start()
        self.frame(app, 10)
        expires = self.frame(app, 11)
        self.assertEqual(expires["notice"]["title"], "Active time is up")
        self.assertFalse(expires["notice"]["blocked"])
        self.assertEqual(service.Notice(**expires["notice"]).palette, 2)
        self.assertEqual(expires["target"], (11, 42))
        self.assertEqual(expires["grace_deadline"], 11 + SAVE_GRACE)
        self.assertIn("5:00", grace_detail(expires["grace_deadline"], 11))
        self.frame(app, 11.5, closed=[11, 43])
        self.assertFalse(app.block.active)
        after_close = self.frame(app, 12, closed=[11, 42])
        self.assertTrue(app.block.active)
        self.assertIsNone(after_close["grace_deadline"])
        self.assertEqual(after_close["notice"]["title"], "Network access paused")
        self.assertTrue(after_close["notice"]["blocked"])
        self.assertEqual(service.Notice(**after_close["notice"]).palette, 1)
        self.assertEqual(app.last_status["network"], "blocked")
        self.assertEqual(app.last_status["cutoff_delay"], 1)
        self.assertEqual(app.stage.finish(12 + BLOCK_PERIOD), "complete")

    def test_busy_admin_status_does_not_interrupt_cutoff_and_is_retried(self):
        app = self.start(weekly=SCHEDULE)
        self.frame(app, 10)
        with patch.object(service, "write_json", side_effect=PermissionError("status.json is busy")):
            expires = self.frame(app, 11)
            self.assertEqual(expires["target"], (11, 42))
            self.assertIsNotNone(expires["grace_deadline"])
            after_close = self.frame(app, 12, closed=[11, 42])
            self.assertTrue(after_close["notice"]["blocked"])
            self.assertTrue(app.block.active)
        stale = json.loads(service.HEALTH.read_text())
        self.assertEqual(stale["network"], "available")
        self.frame(app, 13)
        self.assertEqual(json.loads(service.HEALTH.read_text())["network"], "blocked")
        self.assertEqual(app.events.path.read_text().count("Could not refresh Admin status"), 1)

    def test_grace_expires_and_cutoff_notice_reaches_reconnected_helper(self):
        app = self.start()
        self.frame(app, 10)
        expires = self.frame(app, 11)
        deadline = expires["grace_deadline"]
        self.assertIn("0:01", grace_detail(deadline, deadline - 0.1))
        self.frame(app, deadline - 0.1)
        self.assertFalse(app.block.active)
        self.frame(app, deadline, signals=Signals(online=False), connected=False)
        self.assertTrue(app.block.active)
        self.assertTrue(self.frame(app, deadline + 1)["notice"]["blocked"])
        self.assertIsNone(self.frame(app, deadline + 2)["notice"])

    def test_meter_report_keeps_browser_input_and_gpu_reading_after_user_switches(self):
        app = self.start()
        desktop = Signals("explorer.exe", 10, 41, mouse_at=10, gpu=0)
        browser = Signals("firefox.exe", 11, 42, keyboard_at=11, mouse_at=11, gpu=0)
        self.frame(app, 10, desktop)
        self.frame(app, 11, browser)
        self.frame(app, 12, signals=Signals(online=False), connected=False)
        desk_sample, browser_sample = app.last_status["meter_readings"]
        self.assertFalse(desk_sample["keyboard"])
        self.assertTrue(desk_sample["mouse"])
        self.assertEqual(browser_sample["app"], "firefox.exe")
        self.assertEqual(browser_sample["state"], "gpu_idle")
        self.assertTrue(browser_sample["keyboard"])
        self.assertTrue(browser_sample["mouse"])
        self.assertFalse(browser_sample["gpu_active"])
        self.assertEqual(browser_sample["remaining"], 1)

    def test_sign_out_requires_cutoff_and_only_requests_it_once(self):
        app = self.start(sign_out=True)

        def request(sid):
            self.assertTrue(app.block.active)
            self.assertEqual(sid, CHILD)
            return True

        logoff = Mock(side_effect=request)
        app.agent = SimpleNamespace(request_logoff=logoff, logon=1, session=7, process=SimpleNamespace(pid=42))
        self.assertIn("final countdown", self.frame(app, 10)["notice"]["detail"])
        expires = self.frame(app, 11)
        due = 11 + SIGN_OUT_WARNING
        self.assertEqual(expires["sign_out_deadline"], due)
        self.assertIsNone(expires["target"])
        for now in range(12, due):
            self.frame(app, now)
        logoff.assert_not_called()
        self.assertFalse(app.block.active)
        with patch.object(app.block, "start", side_effect=OSError("Cutoff failed")):
            self.frame(app, due)
        logoff.assert_not_called()
        for now in range(due + 1, due + 4):
            self.frame(app, now)
        self.assertTrue(app.block.active)
        app.agent.logon = 2
        self.frame(app, due + 4)
        self.assertTrue(app.block.active)
        logoff.assert_called_once_with(CHILD)
        self.assertIn("accepted", app.last_status["sign_out_status"])
        log = app.events.path.read_text()
        self.assertLess(log.index("Final sign-out countdown"), log.index("Network cutoff applied"))
        self.assertLess(log.index("Network cutoff applied"), log.index("Windows accepted"))

    def test_sleep_or_a_missing_desktop_requires_a_fresh_countdown(self):
        app = self.start(sign_out=True)
        logoff = Mock()
        app.agent = SimpleNamespace(request_logoff=logoff, logon=1, session=7, process=SimpleNamespace(pid=42))
        self.frame(app, 10)
        self.frame(app, 11)
        resumed = self.frame(app, 400)
        self.assertEqual(resumed["sign_out_deadline"], 400 + SIGN_OUT_WARNING)
        self.frame(app, 401, connected=False)
        unlocked = self.frame(app, 402)
        self.assertEqual(unlocked["sign_out_deadline"], 402 + SIGN_OUT_WARNING)
        logoff.assert_not_called()

    def test_weekly_combined_mode_times_sign_out_from_the_cutoff(self):
        schedule = (Day(0, 1440, 5, "network_then_sign_out"),) * 7
        app = self.start(weekly=schedule)
        logoff = Mock(return_value=True)
        app.agent = SimpleNamespace(request_logoff=logoff, logon=1, session=7, process=SimpleNamespace(pid=42))
        self.frame(app, 10)
        self.assertEqual(self.frame(app, 11)["target"], (11, 42))
        self.frame(app, 12, closed=[11, 42])
        self.assertTrue(app.block.active)
        due = 12 + OFFLINE_BEFORE_SIGN_OUT
        self.assertIsNone(self.frame(app, due - SIGN_OUT_WARNING - 1)["sign_out_deadline"])
        self.assertEqual(self.frame(app, due - SIGN_OUT_WARNING)["sign_out_deadline"], due)
        for now in range(due - SIGN_OUT_WARNING + 1, due):
            self.frame(app, now)
        logoff.assert_not_called()
        self.frame(app, due)
        logoff.assert_called_once_with(CHILD)

        reopened = service.EnforcementService(Event(), stage=True)
        self.frame(reopened, due + 1, connected=False)
        self.assertTrue(reopened.block.active)
        self.assertEqual(reopened.last_status["remaining"], 0)

    def test_weekly_schedule_bounds_access_even_with_available_minutes(self):
        schedule = (Day(480, 1260, 5, "network_only"),) * 7
        self.wall = WALL.replace(hour=21)
        app = self.start(weekly=schedule)
        self.frame(app, 10, connected=False)
        self.assertTrue(app.block.active)
        self.wall = self.wall.replace(hour=8) + timedelta(days=1)
        reopened = self.frame(app, 11, connected=False)
        self.assertFalse(app.block.active)
        self.assertEqual(app.last_status["remaining"], 300)
        self.assertIsNone(reopened["sign_out_deadline"])

    def test_saving_a_larger_allowance_releases_the_cutoff_without_resetting_usage(self):
        app = self.start(weekly=SCHEDULE)
        self.frame(app, 10)
        self.frame(app, 11)
        self.frame(app, 12, closed=[11, 42])
        self.assertTrue(app.block.active)
        longer = (Day(0, 1440, 7, "network_only"),) * 7
        prefs = self.weekly_state.with_name(service.WEEKLY_SETTINGS_NAME)
        write_weekly_settings(prefs, CHILD, longer, "Test")
        self.frame(app, 13, connected=False)
        self.assertFalse(app.block.active)
        self.assertEqual(app.last_status["remaining"], 120)
        self.assertEqual(app.last_status["used"], 300)
        self.assertEqual(read_state(self.weekly_state)[1][DATE], 300)

        reopened = service.EnforcementService(Event(), stage=True)
        self.frame(reopened, 14, connected=False)
        self.assertEqual(reopened.last_status["remaining"], 120)
        self.assertFalse(reopened.block.active)

    def test_malformed_saved_settings_leave_the_current_schedule_in_effect(self):
        app = self.start(weekly=SCHEDULE)
        self.weekly_state.with_name(service.WEEKLY_SETTINGS_NAME).write_text("{", encoding="utf-8")
        self.frame(app, 10)
        self.assertEqual(app.meter.schedule, SCHEDULE)
        self.assertTrue(app.last_status["weekly_error"])

    def parent_action(self, app, now, action, value=None):
        reply = Future()
        app.parent.pending.put_nowait((action, value, reply))
        self.frame(app, now, connected=False)
        return reply.result(timeout=0)

    def request_service(self):
        app = self.start(weekly=(Day(0, 1260, 120, "network_only"),) * 7)
        app.dashboard = SimpleNamespace(server=SimpleNamespace(origin="https://test"))
        app.agent = SimpleNamespace(logon=7, session=4, process=SimpleNamespace(pid=42))
        return app

    def ask(self, app, now=10, minutes=15):
        self.clock.return_value = now
        return app._frame(now, Signals(window=11, pid=42), None, True, request_minutes=minutes)

    def test_first_parent_decision_wins_and_survives_service_restart(self):
        app = self.request_service()
        reply = self.ask(app)
        item = app.parent.snapshot["time_request"]
        self.assertIn("Awaiting", reply["tray"]["request_status"])
        self.assertEqual((item["time"], item["minutes"], item["seconds_left"]), ("12:00", 15, 900))
        self.assertNotIn(item["id"], json.dumps(reply))
        self.ask(app, 11, 30)
        self.assertEqual(app.parent.snapshot["time_request"]["id"], item["id"])
        responses = []
        for decision in ("approve", "approve", "decline"):
            future = Future()
            app.parent.pending.put_nowait((decision, item["id"], future))
            responses.append(future)
        packet = self.frame(app, 12)
        self.assertIn("Approved", responses[0].result(timeout=0))
        for future in responses[1:]:
            self.assertIsInstance(future.exception(timeout=0), ValueError)
        self.assertIsNone(app.parent.snapshot["time_request"])
        self.assertEqual(packet["tray"]["allowance"], 135 * 60)
        self.assertEqual(packet["notice"]["tone"], "approved")
        self.assertEqual(service.Notice(**packet["notice"]).palette, 3)
        report = app._activity_report(7)
        self.assertEqual((report["grants"], report["granted_minutes"]), (1, 15))
        events = app.events.read()
        self.assertEqual(events.count("requested 15 extra minutes"), 1)
        self.assertEqual(events.count("Approved 15 extra minutes"), 1)
        again = service.EnforcementService(Event(), stage=True)
        with self.assertRaises(ValueError):
            self.parent_action(again, 14, "approve", item["id"])
        self.assertEqual(again.parent.snapshot["allowance_seconds"], 135 * 60)

    def test_expiry_survives_restart_rejects_late_grants_and_limits_retries(self):
        app = self.request_service()
        self.ask(app, 10, 5)
        item = app.parent.snapshot["time_request"]
        self.clock.return_value = 500
        restarted = service.EnforcementService(Event(), stage=True)
        restarted.dashboard, restarted.agent = app.dashboard, app.agent
        self.frame(restarted, 509)
        self.assertEqual(restarted.parent.snapshot["time_request"]["seconds_left"], 401)
        late = Future()
        restarted.parent.pending.put_nowait(("approve", item["id"], late))
        packet = self.frame(restarted, 910)
        self.assertIsInstance(late.exception(timeout=0), ValueError)
        self.assertEqual(packet["notice"]["tone"], "expired")
        self.assertEqual(service.Notice(**packet["notice"]).palette, 7)
        self.assertEqual(packet["tray"]["request_status"], "Try again in 5:00")
        self.ask(restarted, 1209, 10)
        self.assertIsNone(restarted.parent.snapshot["time_request"])
        self.ask(restarted, 1210, 10)
        self.assertEqual(restarted.parent.snapshot["time_request"]["minutes"], 10)
        self.assertEqual(restarted.events.read().count("expired unanswered"), 1)
        with self.assertRaises(ValueError):
            self.parent_action(restarted, 1211, "approve", item["id"])

    def test_explicit_admin_stop_preserves_adjustments_and_returns_to_old_format(self):
        app = self.request_service()
        self.parent_action(app, 10, "adjust", 7)
        self.ask(app, 11)
        path = app.controls_path
        saved = json.loads(path.read_text())
        self.assertIn("request", saved)
        self.assertIsNone(read_parent_controls(path, CHILD + "2").request)
        write_json(path, saved | {"request": {"id": "invalid"}})
        damaged = read_parent_controls(path, CHILD)
        self.assertEqual(damaged.minutes, 7)
        self.assertIsNone(damaged.request)
        write_json(path, saved)
        clear_request_on_stop(path)
        del saved["request"]
        self.assertEqual(json.loads(path.read_text()), saved)
        clear_request_on_stop(path)
        self.assertEqual(json.loads(path.read_text()), saved)

    def test_approved_grant_confirmation_then_recalculated_warning(self):
        app = self.request_service()
        # Five minutes used, five left. A five-minute approval re-arms exactly ten.
        app.meter.usage[DATE] = 300
        self.parent_action(app, 10, "adjust", -110)
        self.ask(app, 11, 5)
        self.parent_action(app, 12, "approve", app.controls.request.id)
        self.assertEqual(self.frame(app, 25)["notice"]["tone"], "approved")
        self.assertIsNone(self.frame(app, 26)["notice"])  # One more second of play.
        self.assertEqual(self.frame(app, 38)["notice"]["title"], "9:59 of active time left")

    def test_decline_cooldown_and_kill_switch(self):
        app = self.request_service()
        self.ask(app)
        key = app.controls.request.id
        self.parent_action(app, 11, "decline", key)
        packet = self.frame(app, 12)
        self.assertEqual(packet["notice"]["tone"], "declined")
        self.assertEqual(service.Notice(**packet["notice"]).palette, 6)
        self.assertIn("declined the request", app.events.read())
        self.assertEqual(packet["tray"]["allowance"], 7200)
        self.ask(app, 910)
        self.assertIsNone(app.controls.request)
        self.ask(app, 911)
        key = app.controls.request.id
        self.parent_action(app, 912, "stop")
        self.assertIsNone(app.controls.request)
        self.assertEqual(self.ask(app, 913)["tray"]["request_status"], "Requests disabled")
        with self.assertRaises(ValueError):
            self.parent_action(app, 914, "approve", key)
        self.assertTrue(app.controls.stopped)

    def test_approval_only_adds_minutes_and_cannot_extend_closing_hour(self):
        app = self.request_service()
        self.wall = WALL.replace(hour=20, minute=58)
        self.ask(app)
        item = app.parent.snapshot["time_request"]
        self.assertEqual((item["window_left"], item["closing"]), (120, 1260))
        self.wall = WALL.replace(hour=21)
        self.parent_action(app, 130, "approve", item["id"])
        packet = self.frame(app, 131)
        self.assertEqual(packet["tray"]["allowance"], 135 * 60)
        self.assertEqual(packet["state"], "outside_hours")
        self.assertTrue(app.block.active)
        self.assertEqual(packet["sign_out_reason"], "curfew")
        self.assertEqual(app.controls.restore_until, 0)
        self.assertFalse(app.controls.paused)

    def test_midnight_cancels_outstanding_request(self):
        app = self.request_service()
        self.wall = WALL.replace(hour=23, minute=59)
        self.ask(app)
        key = app.controls.request.id
        self.wall += timedelta(minutes=1)
        with self.assertRaises(ValueError):
            self.parent_action(app, 70, "approve", key)
        self.assertIsNone(app.controls.request)
        self.assertIn("change of day", app.events.read())

    def test_rejected_child_input_or_write_failure_does_not_change_allowance(self):
        app = self.request_service()
        for value in (None, 0, -5, 5.0, True, "approve", {"action": "pause"}, 31):
            self.ask(app, minutes=value)
            self.assertIsNone(app.controls.request)
        dashboard, app.dashboard = app.dashboard, None
        self.assertEqual(self.ask(app)["tray"]["request_status"], "Dashboard offline")
        self.assertIsNone(app.controls.request)
        app.dashboard = dashboard
        with patch.object(service, "write_parent_controls", side_effect=PermissionError()):
            self.assertIn("Save failed", self.ask(app)["tray"]["request_status"])
            self.assertIsNone(app.controls.request)
        self.ask(app, 15, 30)
        key = app.controls.request.id
        with patch.object(service, "write_parent_controls", side_effect=PermissionError()):
            with self.assertRaises(OSError):
                self.parent_action(app, 16, "approve", key)
        self.assertEqual(app.controls.request.id, key)
        self.assertEqual(app.parent.snapshot["allowance_seconds"], 7200)
        self.parent_action(app, 17, "approve", key)
        self.assertEqual(app.parent.snapshot["allowance_seconds"], 9000)

    def test_parent_time_extension_unblocks_without_erasing_time_already_used(self):
        app = self.start(weekly=SCHEDULE)
        self.frame(app, 10)
        self.frame(app, 11)
        self.frame(app, 12, closed=[11, 42])
        self.assertTrue(app.block.active)
        self.parent_action(app, 13, "adjust", 2)
        self.assertFalse(app.block.active)
        self.assertEqual(app.parent.snapshot["used"], 300)
        self.assertEqual(app.parent.snapshot["remaining"], 120)
        self.assertEqual(app.meter.schedule[WALL.weekday()].allowance, 5)
        renewed = service.EnforcementService(Event(), stage=True)
        self.frame(renewed, 14, connected=False)
        self.assertEqual(renewed.parent.snapshot["remaining"], 120)

    def test_child_tray_follows_balance_overrides_and_saved_schedule_without_lan(self):
        app = self.start(weekly=(Day(480, 1260, 20, "network_only"),) * 7)
        self.assertIsNone(app.dashboard)
        self.frame(app, 10)
        self.assertEqual(self.frame(app, 11)["tray"]["remaining"], 900)
        idle = Signals(window=11, pid=42, gpu=8)
        for now, adjustment, expected in ((12, 4, 1140), (15, -9, 600), (18, -5, 300)):
            self.parent_action(app, now, "adjust", adjustment)
            packet = self.frame(app, now + 1, idle)
            self.assertEqual(packet["tray"]["remaining"], expected)
            self.assertEqual(packet["tray"]["remaining"], app.parent.snapshot["remaining"])
            self.assertEqual(packet["tray"]["allowance"], app.parent.snapshot["allowance_seconds"])
            self.assertEqual(child_view(packet, now + 1).schedule[2], "20m")
        self.parent_action(app, 20, "pause")
        self.assertEqual(child_view(self.frame(app, 21), 21).status, "Free until midnight")
        self.parent_action(app, 22, "resume")
        self.parent_action(app, 23, "restore", 5)
        self.assertEqual(child_view(self.frame(app, 24), 24).status, "Access for 00:04:59")
        prefs = self.weekly_state.with_name(service.WEEKLY_SETTINGS_NAME)
        changed = (Day(600, 1200, 60, "sign_out"),) * 7
        write_weekly_settings(prefs, CHILD, changed, "Israel Standard Time")
        view = child_view(self.frame(app, 25), 25)
        self.assertEqual(view.week[0][0], "Sunday")
        self.assertEqual(view.schedule, ("Tuesday", "10:00 – 20:00", "1h", "Sign out"))
        self.wall += timedelta(days=1)
        self.assertEqual(child_view(self.frame(app, 26), 26).today, "Wednesday")

    def test_controller_is_visible_in_diagnostics_and_charged_once(self):
        app = self.start(weekly=(Day(0, 1440, 60, "network_only"),) * 7)
        pad = Signals("game.exe", 11, 42, gpu=1, controller_connected=True, controller_at=10)
        self.frame(app, 10, pad)
        self.assertEqual(self.frame(app, 11, pad)["tray"]["used"], 300)
        reading = app.last_status["meter_readings"][-1]
        self.assertEqual((reading["keyboard"], reading["mouse"], reading["controller"]), (False, False, True))
        self.assertEqual(self.frame(app, 40, pad)["state"], "afk")
        self.assertIs(app.last_status["meter_readings"][-1]["controller"], False)
        self.frame(app, 41, Signals("game.exe", 11, 42, gpu=3))
        self.assertIsNone(app.last_status["meter_readings"][-1]["controller"])

    def test_overlay_preference_survives_restart_and_new_day_and_is_separate_per_pc(self):
        app = self.start(weekly=SCHEDULE)
        self.assertTrue(self.frame(app, 10)["tray"]["overlay_sound"])
        for invalid in (0, 1, "off", {"stop": True}, [False]):
            app._frame(10, self.game, None, True, overlay_sound=invalid)
        app._frame(10, self.game, None, False, overlay_sound=False)
        self.assertFalse(app.sound_path.exists())
        muted = app._frame(10, self.game, None, True, overlay_sound=False)
        self.assertFalse(muted["tray"]["overlay_sound"])
        self.assertEqual(json.loads(app.sound_path.read_text()), {"enabled": False})
        self.wall += timedelta(days=1)
        restarted = self.start(weekly=SCHEDULE)
        self.assertFalse(self.frame(restarted, 11)["tray"]["overlay_sound"])
        with patch.object(service, "WEEKLY_STATE", self.weekly_state.with_name("second") / "weekly.json"):
            write_state(service.WEEKLY_STATE, SCHEDULE, {})
            other = service.EnforcementService(Event(), stage=True)
            self.assertTrue(other.overlay_sound)
        restarted._frame(12, self.game, None, True, overlay_sound=True)
        self.assertTrue(self.start(weekly=SCHEDULE).overlay_sound)

    def test_overlay_preference_bad_file_or_failed_save_does_not_block_enforcement(self):
        path = self.weekly_state.with_name("overlay-sound.json")
        path.write_text('{"enabled": 0}')
        app = self.start(weekly=SCHEDULE)
        self.assertTrue(app.overlay_sound)
        self.assertTrue(app.sound_error)
        write_json(path, {"enabled": True})
        app = self.start(weekly=SCHEDULE)
        with patch.object(service, "write_json", side_effect=OSError("disk unavailable")):
            packet = app._frame(10, self.game, None, True, overlay_sound=False)
        self.assertTrue(packet["tray"]["overlay_sound"])
        self.assertTrue(packet["tray"]["sound_error"])
        packet = app._frame(11, self.game, None, True, overlay_sound=False)
        self.assertEqual(packet["state"], "allowance_used")
        self.assertFalse(packet["tray"]["overlay_sound"])
        self.assertFalse(packet["tray"]["sound_error"])

    def test_view_is_weekly_child_only_and_fits_in_the_protected_pipe(self):
        app = self.start(weekly=(Day(0, 1440, 1440, "network_then_sign_out"),) * 7)
        app.child_name = "🎮" * 128
        packet = self.frame(app, 10)
        self.assertEqual(set(packet["tray"]), {
            "name", "today", "remaining", "used", "allowance", "curfew_in", "network",
            "paused", "stopped", "restore_in", "week", "request_status", "overlay_sound", "sound_error",
        })
        self.assertEqual(len(packet["tray"]["name"]), 32)
        self.assertNotIn(CHILD, json.dumps(packet))
        packet["check_identity"] = "a" * 16
        packet["notice"] = {"title": "Word " * 20, "detail": "Save now. " * 18}
        self.assertLess(len(json.dumps(packet, separators=(",", ":")).encode()), 4096)
        self.assertNotIn("tray", self.frame(app, 11, connected=False))
        self.assertNotIn("tray", self.frame(self.start(), 12))

    def test_foreground_switches_are_separate_from_counted_time_and_clear_on_disconnect(self):
        app = self.start(weekly=SCHEDULE)
        app.agent = SimpleNamespace(logon=7, process=SimpleNamespace(pid=42))
        game = Signals(window=10, pid=42, foreground="RobloxPlayerBeta.exe")
        self.frame(app, 10, game)
        self.assertEqual(app.parent.snapshot["foreground"], "RobloxPlayerBeta.exe")
        self.assertEqual(app.parent.snapshot["state"], "afk")
        self.frame(app, 11, Signals(window=12, pid=43, foreground="robloxplayerbeta.exe"))
        self.frame(app, 12, Signals(window=200, foreground="STASI", exempt=True))
        self.assertEqual(app.parent.snapshot["foreground"], "")
        self.frame(app, 13, game)
        self.wall += timedelta(seconds=4)
        self.frame(app, 14, Signals(window=15, pid=15, foreground=r"C:\Private\firefox.exe"))
        self.assertEqual(app.parent.snapshot["foreground"], "firefox.exe")
        self.frame(app, 15, Signals())
        self.assertEqual(app.parent.snapshot["foreground"], "")
        self.wall += timedelta(seconds=2)
        self.frame(app, 16, game)
        self.frame(app, 17, connected=False)
        self.assertEqual(app.parent.snapshot["foreground"], "")
        self.assertEqual(app.parent.snapshot["used"], 299)
        entries = app.app_events.read()
        self.assertEqual(entries.count("Foreground app"), 3)
        self.assertEqual(entries.count("RobloxPlayerBeta.exe"), 2)
        self.assertIn("12:00:04  Foreground app · firefox.exe", entries)
        self.assertNotIn("Private", entries)
        self.assertNotIn("STASI", entries)
        app.agent.logon = 8
        self.frame(app, 18, game)
        self.assertEqual(app.app_events.read().count("RobloxPlayerBeta.exe"), 3)

    def test_failed_foreground_log_write_does_not_interrupt_enforcement(self):
        app = self.start(weekly=SCHEDULE)
        game = Signals(window=10, pid=42, foreground="game.exe", keyboard_at=10, gpu=1)
        with patch.object(app.app_events, "write", side_effect=PermissionError()) as write:
            self.frame(app, 10, game)
            self.frame(app, 11, game)
            write.assert_called_once()
        self.assertEqual(app.parent.snapshot["state"], "allowance_used")
        self.assertTrue(app.parent.snapshot["alerts"])
        self.frame(app, 15, game)
        self.assertFalse(app.parent.snapshot["alerts"])
        self.assertIn("game.exe", app.app_events.read())

    def test_child_view_does_not_replace_a_game_in_save_grace(self):
        app = self.start(weekly=SCHEDULE)
        self.frame(app, 10)
        self.frame(app, 11)
        popup = Signals(window=200, foreground="STASI", exempt=True)
        packet = self.frame(app, 12, popup)
        self.assertEqual(packet["target"], (11, 42))
        self.assertEqual(child_view(packet, 12).internet, "Save now")
        packet = self.frame(app, 13, popup, closed=[11, 42])
        self.assertEqual(child_view(packet, 13).internet, "Paused")
        self.assertTrue(app.block.active)

    def test_parent_grant_and_pause_emit_distinct_timed_notices_to_the_current_logon(self):
        app = self.start(weekly=(Day(0, 1440, 20, "network_only"),) * 7)
        app.agent = SimpleNamespace(logon=1, session=7, process=SimpleNamespace(pid=42))
        self.frame(app, 10)
        self.parent_action(app, 11, "adjust", 2)
        extra = service.Notice(**self.frame(app, 12)["notice"])
        self.assertEqual((extra.title, extra.palette, extra.seconds), ("2 minutes added", 3, 12.5))
        self.parent_action(app, 13, "pause")
        self.assertIsNone(self.frame(app, 14)["notice"])
        pause = service.Notice(**self.frame(app, 25)["notice"])
        self.assertEqual((pause.title, pause.palette, pause.seconds), ("Restrictions lifted until midnight", 4, 12.5))
        self.assertIsNone(self.frame(app, 26)["notice"])

    def test_adjusted_allowance_rearms_ten_and_five_minute_warnings_after_low_balance(self):
        app = self.start(weekly=SCHEDULE)
        app.agent = SimpleNamespace(logon=1, session=7, process=SimpleNamespace(pid=42))
        self.game = Signals(window=11, pid=42, gpu=4)
        app.meter.usage[DATE] = 240
        self.assertEqual(self.frame(app, 10)["notice"]["title"], "1:00 of active time left")

        self.parent_action(app, 23, "adjust", 9)
        at_ten = self.frame(app, 24)
        self.assertEqual(app.parent.snapshot["remaining"], 600)
        self.assertEqual(at_ten["notice"]["title"], "10:00 of active time left")
        self.assertIsNone(self.frame(app, 25)["notice"])
        self.assertEqual(self.frame(app, 37)["notice"]["title"], "9 minutes added")

        self.parent_action(app, 38, "adjust", -5)
        self.assertEqual(app.parent.snapshot["remaining"], 300)
        self.assertIsNone(self.frame(app, 39)["notice"])
        self.assertEqual(self.frame(app, 50)["notice"]["title"], "5:00 of active time left")
        self.assertIsNone(self.frame(app, 51)["notice"])

    def test_cutoff_sign_in_notice_shows_once_per_logon(self):
        app = self.start(weekly=SCHEDULE)
        app.agent = SimpleNamespace(logon=1, session=7, process=SimpleNamespace(pid=42))
        self.frame(app, 10)
        self.frame(app, 11)
        cutoff = service.Notice(**self.frame(app, 12, closed=[11, 42])["notice"])
        self.assertEqual(cutoff.palette, 1)
        self.frame(app, 13, connected=False)
        self.assertIsNone(self.frame(app, 14)["notice"])
        app.agent.logon = 2
        login = service.Notice(**self.frame(app, 15)["notice"])
        self.assertEqual((login.title, login.palette, login.seconds), ("Internet access is paused", 6, 12.5))
        self.assertIsNone(self.frame(app, 16)["notice"])

    def test_parent_pause_and_resume_override_curfew_then_pause_expires_at_midnight(self):
        app = self.start(weekly=(Day(480, 1260, 5, "network_only"),) * 7)
        self.wall = WALL.replace(hour=23, minute=59)
        self.frame(app, 10, connected=False)
        self.assertTrue(app.block.active)
        self.parent_action(app, 11, "pause")
        self.assertFalse(app.block.active)
        self.assertTrue(app.parent.snapshot["paused"])
        self.parent_action(app, 12, "resume")
        self.assertTrue(app.block.active)
        self.parent_action(app, 13, "pause")
        self.wall += timedelta(minutes=1)
        self.frame(app, 14, connected=False)
        self.assertTrue(app.block.active)
        self.assertFalse(app.parent.snapshot["paused"])

    def test_kill_switch_blocks_now_warns_before_sign_out_and_keeps_curfew_reason(self):
        app = self.start(weekly=(Day(480, 1260, 5, "network_only"),) * 7)
        stop_child = Mock(return_value=True)
        app.agent = SimpleNamespace(logon=24, session=7, process=SimpleNamespace(pid=42), request_logoff=stop_child)
        result = self.parent_action(app, 10, "stop")
        self.assertIn("Internet cutoff active", result)
        stop_child.assert_not_called()
        self.assertTrue(app.block.active)
        self.assertTrue(app.parent.snapshot["stopped"])
        packet = self.frame(app, 11)
        due = 11 + KILL_SWITCH_WARNING
        self.assertEqual(due - 11, 25)
        self.assertEqual(packet["sign_out_deadline"], due)
        self.assertEqual(packet["sign_out_reason"], "parent")
        self.assertEqual(child_view(packet, 11).status, "Sign-out in 00:25")
        for now in range(12, due):
            self.frame(app, now)
        stop_child.assert_not_called()
        self.frame(app, due)
        stop_child.assert_called_once_with(CHILD)
        self.wall = WALL.replace(hour=22)
        app.agent.logon = 25
        packet = self.frame(app, due + 1)
        self.assertEqual(packet["sign_out_reason"], "curfew")
        self.assertEqual(packet["sign_out_deadline"], due + 1 + SIGN_OUT_WARNING)
        self.wall = WALL
        self.parent_action(app, due + 2, "restore", 15)
        self.assertFalse(app.block.active)
        self.assertFalse(app.parent.snapshot["stopped"])
        self.assertGreater(app.parent.snapshot["restore_until"], 0)

    def test_weekly_start_clears_saved_stop_but_service_restart_keeps_it(self):
        app = self.start(weekly=SCHEDULE)
        self.parent_action(app, 10, "adjust", 2)
        self.parent_action(app, 11, "stop")

        restarted = service.EnforcementService(Event(), stage=True)
        restarted.agent = SimpleNamespace(logon=24, session=7, process=SimpleNamespace(pid=42))
        blocked = self.frame(restarted, 12)
        self.assertEqual(blocked["sign_out_deadline"], 12 + SIGN_OUT_WARNING)
        self.assertTrue(restarted.block.active)
        self.assertEqual(restarted.parent.snapshot["remaining"], 121)

        resume_parent_controls(restarted.controls_path, CHILD)
        resumed = service.EnforcementService(Event(), stage=True)
        resumed.agent = restarted.agent
        allowed = self.frame(resumed, 13)
        self.assertIsNone(allowed["sign_out_deadline"])
        self.assertFalse(resumed.block.active)
        self.assertFalse(resumed.parent.snapshot["stopped"])
        self.assertEqual(resumed.parent.snapshot["used"], 299)
        self.assertEqual(resumed.parent.snapshot["remaining"], 121)

    def test_subtraction_exhausts_without_creating_debt_even_with_partial_minutes(self):
        for used in (3300, 3330.6):
            with self.subTest(used=used):
                self.weekly_state.with_name(service.CONTROLS_NAME).unlink(missing_ok=True)
                app = self.start(weekly=(Day(0, 1440, 60, "network_only"),) * 7)
                app.agent = SimpleNamespace(logon=12, session=7, process=SimpleNamespace(pid=42))
                app.meter.usage[DATE] = used
                self.parent_action(app, 10, "adjust", -15)
                self.assertEqual(app.parent.snapshot["remaining"], 0)
                self.assertTrue(app.block.active)
                restarted = service.EnforcementService(Event(), stage=True)
                restarted.agent = app.agent
                self.parent_action(restarted, 11, "adjust", 5)
                self.assertEqual(restarted.parent.snapshot["remaining"], 300)
                self.assertFalse(restarted.block.active)
                self.assertEqual(restarted.meter.usage[DATE], used)
                self.assertEqual(self.frame(restarted, 12)["notice"]["title"], "5:00 of active time left")
                self.assertEqual(self.frame(restarted, 25)["notice"]["title"], "5 minutes added")

    def test_two_queued_parent_changes_apply_in_order(self):
        app = self.start(weekly=SCHEDULE)
        replies = [Future(), Future()]
        for change, result in zip([10, -3], replies):
            app.parent.pending.put_nowait(("adjust", change, result))
        self.frame(app, 10, connected=False)
        for result in replies:
            self.assertTrue(result.result(timeout=0))
        self.assertEqual(app.parent.snapshot["remaining"], 421)

    def test_temporary_restore_preserves_kill_switch_through_restart_and_expiry(self):
        with patch.object(service.time, "time", return_value=10000) as clock:
            app = self.start(weekly=SCHEDULE)
            self.parent_action(app, 10, "stop")
            self.parent_action(app, 11, "restore", 1)
            self.assertFalse(app.block.active)
            self.assertTrue(app.parent.snapshot["stop_after_restore"])
            clock.return_value = 10040
            restarted = service.EnforcementService(Event(), stage=True)
            restarted.agent = SimpleNamespace(logon=7, session=7, process=SimpleNamespace(pid=42))
            self.frame(restarted, 51)
            self.assertFalse(restarted.block.active)
            clock.return_value = 10060
            expired = self.frame(restarted, 71)
            self.assertTrue(restarted.block.active)
            self.assertTrue(restarted.parent.snapshot["stopped"])
            self.assertEqual(expired["sign_out_deadline"], 71 + SIGN_OUT_WARNING)
            self.parent_action(restarted, 72, "resume")
            self.assertFalse(restarted.block.active)
            self.assertFalse(restarted.parent.snapshot["stopped"])

    def start_curfew_sign_out(self):
        self.wall = WALL.replace(hour=7, minute=3, second=18)
        app = self.start(weekly=(Day(480, 1260, 120, "network_only"),) * 7)
        app.agent = SimpleNamespace(logon=9, session=7, process=SimpleNamespace(pid=42),
                                    request_logoff=Mock(return_value=True))
        for now in range(10, 71):
            self.frame(app, now)
        app.agent.request_logoff.assert_called_once_with(CHILD)
        self.assertTrue(app.block.active)
        self.assertTrue(app.parent.snapshot["verifying_sign_out"])
        return app

    def test_curfew_token_missing_quick_relogin_and_pause_until_midnight(self):
        app = self.start_curfew_sign_out()
        missing = FileNotFoundError()
        missing.winerror = 2
        with patch("screentime.session_windows.session_logon", side_effect=missing), patch(
            "screentime.session_windows.session_exists", return_value=True,
        ) as exists:
            for now in (74, 76, 78, 80):
                self.frame(app, now, connected=False)
                self.assertFalse(app.parent.snapshot["alerts"])
            exists.assert_called_with(7)
            app.agent.logon = 10  # Windows may reuse the numeric session ID.
            returned = self.frame(app, 81)
            self.assertEqual(returned["sign_out_deadline"], 81 + SIGN_OUT_WARNING)
            self.assertFalse(app.parent.snapshot["verifying_sign_out"])
            self.assertIsNone(app.sign_out_attempt)
            for now in range(82, 94):
                self.frame(app, now)
            self.parent_action(app, 94, "pause")
            self.assertTrue(app.parent.snapshot["paused"])
            self.assertFalse(app.block.active)
            self.assertIsNone(self.frame(app, 142)["sign_out_deadline"])
            app.agent.request_logoff.assert_called_once_with(CHILD)
        log = app.events.read()
        self.assertEqual(log.count("verification pending"), 1)
        self.assertIn("WinError 2", log)
        self.assertIn("Previous retries cancelled", log)
        self.assertEqual(log.count("New child login detected"), 1)
        self.assertEqual(log.count("Final sign-out countdown queued. Outside allowed hours."), 2)
        self.assertNotIn("Retrying sign-out for the same", log)
        self.assertNotIn("Windows confirmed", log)

    def test_missing_token_and_independently_absent_session_confirm_sign_out(self):
        app = self.start_curfew_sign_out()
        with patch("screentime.session_windows.session_logon", side_effect=FileNotFoundError()), patch(
            "screentime.session_windows.session_exists", return_value=False,
        ) as exists:
            self.frame(app, 71, connected=False)
            exists.assert_called_once_with(7)
        self.assertFalse(app.parent.snapshot["alerts"])
        self.assertFalse(app.parent.snapshot["verifying_sign_out"])
        self.assertIn("Windows confirmed", app.events.read())
        self.assertIsNone(app.sign_out_attempt)

    def test_verification_timeout_is_bounded_and_recovers_without_another_logoff(self):
        app = self.start_curfew_sign_out()
        with patch("screentime.session_windows.session_logon", side_effect=FileNotFoundError()), patch(
            "screentime.session_windows.session_exists", side_effect=PermissionError(),
        ):
            for now in range(71, 85):
                self.frame(app, now, connected=False)
                self.assertFalse(app.parent.snapshot["alerts"])
            for now in range(85, 91):
                self.frame(app, now, connected=False)
                self.assertIn("15 seconds", app.parent.snapshot["alerts"][0])
        self.assertEqual(app.events.read().count("could not confirm sign-out"), 1)
        self.assertNotIn("Windows confirmed", app.events.read())
        self.frame(app, 95, connected=False)
        self.assertFalse(app.parent.snapshot["alerts"])
        self.assertIsNone(app.sign_out_attempt)
        app.agent.request_logoff.assert_called_once_with(CHILD)

    def test_sign_out_errors_and_unconfirmed_success_are_bounded(self):
        for response in (OSError("Windows rejected sign-out"), True, False):
            with self.subTest(response=response):
                self.weekly_state.with_name(service.CONTROLS_NAME).unlink(missing_ok=True)
                self.clock.return_value = 10
                app = self.start(weekly=(Day(0, 1440, 5, "sign_out"),) * 7)
                request = Mock(side_effect=[response] * 3)
                app.agent = SimpleNamespace(logon=9, session=7, process=SimpleNamespace(pid=42), request_logoff=request)
                with patch("screentime.session_windows.session_logon", return_value=9):
                    for now in range(10, 270):
                        self.frame(app, now)
                self.assertEqual(request.call_count, 3)
                self.assertIn("Retrying sign-out for the same child login", app.events.read())
                self.assertIn("three attempts", app.parent.snapshot["alerts"][0])
                self.parent_action(app, 271, "adjust", 5)
                self.assertFalse(app.parent.snapshot["alerts"])
                self.assertIsNone(app.sign_out_attempt)

    def test_sign_out_retry_is_verified_and_does_not_target_next_session(self):
        app = self.start(weekly=(Day(0, 1440, 5, "sign_out"),) * 7)
        request = Mock(side_effect=[PermissionError("busy"), True])
        app.agent = SimpleNamespace(logon=9, session=7, process=SimpleNamespace(pid=42), request_logoff=request)
        with patch("screentime.session_windows.session_logon", return_value=9) as probe:
            for now in range(10, 78):
                self.frame(app, now)
            self.assertEqual(request.call_count, 2)
            probe.assert_called_with(7, CHILD)
            probe.return_value = None
            self.assertIsNone(self.frame(app, 79)["sign_out_deadline"])
            self.assertIn("confirmed", app.sign_out_status)
            app.agent.logon = 10
            self.assertEqual(self.frame(app, 80)["sign_out_deadline"], 80 + SIGN_OUT_WARNING)
            self.assertEqual(request.call_count, 2)

    def test_grant_cancels_countdown_while_same_child_keeps_playing(self):
        app = self.start(weekly=(Day(0, 1440, 5, "sign_out"),) * 7)
        request = Mock()
        app.agent = SimpleNamespace(logon=9, session=7, process=SimpleNamespace(pid=42), request_logoff=request)
        self.frame(app, 10)
        self.assertIsNotNone(self.frame(app, 11)["sign_out_deadline"])
        app.parent.pending.put_nowait(("adjust", 5, Future()))
        for now in range(12, 90):
            self.assertIsNone(self.frame(app, now)["sign_out_deadline"])
        request.assert_not_called()

    def test_unresponsive_monitor_requires_verified_console_and_recovers(self):
        app = self.start(weekly=SCHEDULE)
        def absent(now, logon):
            self.clock.return_value = now
            return app._frame(now, Signals(online=False), None, False, missing_logon=logon)

        for now in range(10, 50):
            absent(now, None)
        self.assertFalse(app.block.active)
        absent(51, 5)
        absent(300, 5)  # resumed after sleep
        for now in range(301, 330):
            absent(now, 5)
        self.assertFalse(app.block.active)
        absent(330, 5)
        self.assertTrue(app.block.active)
        self.assertTrue(app.parent.snapshot["alerts"])
        self.assertEqual(app.parent.snapshot["used"], 299)
        self.frame(app, 331, Signals(window=11, pid=42, gpu=5))
        self.assertFalse(app.block.active)
        self.assertFalse(app.parent.snapshot["alerts"])
        self.assertEqual(app.parent.snapshot["state"], "afk")
        for now in range(332, 364):
            absent(now, 5)
        self.assertTrue(app.block.active)
        app.parent.pending.put_nowait(("restore", 5, Future()))
        absent(364, 5)
        self.assertFalse(app.block.active)
        absent(365, None)
        self.assertFalse(app.parent.snapshot["alerts"])

    def test_clock_jumps_do_not_reset_the_balance_or_extend_restoration(self):
        with patch.object(service.time, "time", return_value=10000) as epoch:
            app = self.start(weekly=SCHEDULE)
            app.clock.at = lambda stamp: WALL + timedelta(seconds=stamp - 10000)
            self.parent_action(app, 10, "restore", 1)
            for stamp, now in [(96400, 11), (-76400, 71)]:
                epoch.return_value = stamp
                self.frame(app, now, connected=False)
                self.assertEqual(app.parent.snapshot["date"], DATE)
                self.assertEqual(app.parent.snapshot["used"], 299)
                self.assertTrue(app.parent.snapshot["alerts"])
            self.assertIsNone(app.parent.snapshot["restore_until"])
            epoch.return_value = 10062
            self.frame(app, 72, connected=False)
            self.assertFalse(app.parent.snapshot["alerts"])
            epoch.return_value += 86400
            self.frame(app, 86472, connected=False)
            self.assertEqual(app.parent.snapshot["used"], 0)

    def test_busy_usage_file_preserves_latest_balance_and_enforcement(self):
        app = self.start(weekly=SCHEDULE)
        self.frame(app, 10)
        with patch.object(service, "write_state", side_effect=PermissionError("busy")) as write:
            self.frame(app, 11)
            self.frame(app, 12, closed=[11, 42])
            self.assertTrue(app.block.active)
            self.assertTrue(app.parent.snapshot["alerts"])
            self.assertEqual(read_state(self.weekly_state)[1][DATE], 299)
            write.assert_called_once()
        self.frame(app, 14)
        self.assertEqual(read_state(self.weekly_state)[1][DATE], 300)
        self.assertFalse(app.parent.snapshot["alerts"])
        self.assertTrue(app.block.active)

    def test_weekly_sign_out_only_preserves_network_during_final_warning(self):
        app = self.start(weekly=(Day(0, 1440, 5, "sign_out"),) * 7)
        logoff = Mock(return_value=True)
        app.agent = SimpleNamespace(request_logoff=logoff, logon=1, session=7, process=SimpleNamespace(pid=42))
        for now in range(10, 11 + SIGN_OUT_WARNING):
            self.frame(app, now)
        self.assertFalse(app.block.active)
        logoff.assert_not_called()
        self.frame(app, 11 + SIGN_OUT_WARNING)
        logoff.assert_called_once_with(CHILD)
        self.assertFalse(app.block.active)

    def test_sign_out_setting_has_no_effect_on_resident_service(self):
        app = self.start(sign_out=True, stage=False)
        logoff = Mock()
        app.agent = SimpleNamespace(request_logoff=logoff, logon=1, session=7, process=SimpleNamespace(pid=42))
        self.frame(app, 10)
        self.frame(app, 11)
        self.frame(app, 12, closed=[11, 42])
        self.assertTrue(app.block.active)
        logoff.assert_not_called()


class EventLogCases(unittest.TestCase):
    def test_export_combines_local_app_changes_in_order_and_clear_covers_all_logs(self):
        with TemporaryDirectory() as folder:
            folder = Path(folder)
            events = EventLog(folder / "events.txt")
            apps = EventLog(folder / "foreground-events.txt")
            errors = EventLog(folder / "admin-errors.txt")
            events.write(WALL, "Schedule started.")
            events.write(WALL + timedelta(seconds=10), "Network cutoff applied.")
            apps.write(WALL + timedelta(seconds=5), "Foreground app · game.exe")
            report = combined_events(events, errors, WALL)
            self.assertLess(report.index("Schedule started"), report.index("game.exe"))
            self.assertLess(report.index("game.exe"), report.index("Network cutoff"))
            self.assertEqual(report.count("Screen Time |"), 1)
            events.write(WALL + timedelta(days=31), "New month.")
            self.assertNotIn("game.exe", combined_events(events, errors, WALL + timedelta(days=31)))
            clear_events(folder)
            self.assertFalse(apps.read())
            self.assertFalse(combined_events(events, errors, WALL))

    def test_clear_resets_both_text_logs_and_keeps_active_writer_working(self):
        with TemporaryDirectory() as folder:
            folder = Path(folder)
            events = EventLog(folder / "events.txt")
            errors = EventLog(folder / "admin-errors.txt")
            ledger = folder / "activity.sqlite3"
            ledger.write_bytes(b"usage ledger")
            events.write(WALL, "Previous event.")
            errors.write(WALL, "Previous error.")

            clear_events(folder)
            self.assertEqual(combined_events(events, errors, WALL), "")
            self.assertEqual(ledger.read_bytes(), b"usage ledger")

            events.write(WALL, "New event.")
            errors.write(WALL, "New error.")
            report = combined_events(events, errors, WALL)
            self.assertTrue(report.startswith("Screen Time | 2026-12\n"))
            self.assertIn("New event.", report)
            self.assertIn("New error.", report)
            self.assertNotIn("Previous", report)

    def test_admin_diagnostic_keeps_windows_cause_and_omits_raw_error_values(self):
        with TemporaryDirectory() as folder:
            log = EventLog(Path(folder) / "admin-errors.txt")
            error = PermissionError(13, "Access denied", str(Path(folder) / "screen-time-test.tmp"))
            error.filename2 = str(Path(folder) / "status.json")
            error.winerror = 5
            try:
                try:
                    raise error
                except PermissionError as cause:
                    raise OSError("Example private input") from cause
            except OSError as failure:
                log.write(WALL, f"Start weekly schedule failed. {describe_error(failure)}")

            entry = log.read(month=WALL.strftime("%Y-%m"))
            self.assertIn("Start weekly schedule failed", entry)
            self.assertIn("PermissionError [WinError 5] (status.json)", entry)
            self.assertIn("test_active_trial.py:", entry)
            self.assertNotIn("Example private input", entry)
            self.assertNotIn(folder, entry)
            self.assertEqual(log.read(month="2027-01"), "")

    def test_log_rolls_over_on_the_first_and_preserves_current_entries_on_upgrade(self):
        with TemporaryDirectory() as temp:
            path = Path(temp) / "events.txt"
            new_month = datetime(2027, 1, 1)
            path.write_text("Screen Time | 2026-W51\n2026-12-18 13:00:00  Started.\n")
            log = EventLog(path)
            log.rotate(new_month - timedelta(days=1))
            self.assertIn("Started.", path.read_text())
            log.rotate(new_month)
            self.assertIn("Screen Time | 2027-01", path.read_text())
            self.assertNotIn("Started.", path.read_text())

    def test_reopen_preserves_current_month_and_replaces_old_month(self):
        with TemporaryDirectory() as temp:
            path = Path(temp) / "events.txt"
            EventLog(path).write(WALL, "Warning sent.")
            EventLog(path).write(WALL, "Network cutoff applied.")
            self.assertIn("2026-12-15 12:00:00  Warning sent.", path.read_text())
            self.assertIn("Network cutoff applied.", path.read_text())
            EventLog(path).write(WALL + timedelta(days=7), "Weekly schedule started.")
            self.assertIn("Warning sent.", path.read_text())
            EventLog(path).write(WALL.replace(month=1, year=2027), "Weekly schedule started.")
            self.assertNotIn("Warning sent.", path.read_text())
            self.assertIn("Weekly schedule started.", path.read_text())

    def test_log_keeps_recent_entries_inside_size_limit(self):
        with TemporaryDirectory() as temp:
            path = Path(temp) / "events.txt"
            log = EventLog(path)
            for _ in range(200):
                log.write(WALL, "Repeated event. " * 30)
            log.write(WALL, "Network rules removed.")
            self.assertLessEqual(path.stat().st_size, log.LIMIT)
            self.assertTrue(path.read_text().endswith("Network rules removed.\n"))
