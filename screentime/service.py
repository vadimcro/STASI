# Project: STASI
# Date: 2026-12-22
# Author: Vadim K.Riez

"""Administrator-installed Windows screen-time enforcement."""
from argparse import ArgumentParser
from dataclasses import asdict, replace
from datetime import datetime, timedelta
from math import ceil
from pathlib import Path
from threading import Event
import json
import os
import sqlite3
import time

from .enforcement import (
    KILL_SWITCH_WARNING, OFFLINE_BEFORE_SIGN_OUT, SIGN_OUT_WARNING,
    NetworkGate, SignOutCountdown, child_sid, last_day_exhausted,
)
from .dashboard_settings import CONFIG_NAME as DASHBOARD_CONFIG_NAME, load_dashboard_settings
from .activity_log import ActivityLog
from .event_log import FOREGROUND_EVENTS_NAME, SERVICE_EVENTS_NAME, EventLog, describe_error
from .model import Day, Meter, Notice, SAVE_GRACE, SHORT_NOTICE_SECONDS, Signals, weekday_order
from .parent_controls import (
    CONTROLS_NAME, EXPIRY_WAIT, REQUEST_MINUTES, DayControls, ParentMailbox,
    read_parent_controls, write_parent_controls,
)
from .reliability import ClockGuard, DesktopHealth, SignOutAttempt
from .staging import ActiveTest
from .storage import read_state, read_weekly_settings, write_json, write_state, write_weekly_settings

NAME = "HomeScreenTime"
STAGE_NAME = "HomeScreenTimeStage"
DATA = Path(__file__).resolve().parents[1] / "data"
STATE = DATA / "state.json"
WEEKLY_STATE = DATA / "weekly.json"
WEEKLY_SETTINGS_NAME = "weekly-settings.json"
CONFIG = DATA / "target.json"
OVERRIDE = DATA / "override.json"
HEALTH = DATA / "status.json"


def duration_text(seconds):
    minutes, seconds = divmod(seconds, 60)
    parts = []
    if minutes or not seconds:
        parts.append(f"{minutes} minute" + ("" if minutes == 1 else "s"))
    if seconds:
        parts.append(f"{seconds} second" + ("" if seconds == 1 else "s"))
    return " ".join(parts)


def minute(value, end=False):
    if value == "24:00" and end:
        return 1440
    parsed = datetime.strptime(value, "%H:%M")
    return parsed.hour * 60 + parsed.minute


def prepare(sid, start, end, allowance, zone):
    sid = child_sid(sid)
    begin, finish = minute(start), minute(end, end=True)
    if begin >= finish or not 1 <= allowance <= 1440:
        raise ValueError("Choose increasing daily hours and 1–1440 active minutes.")
    write_json(CONFIG, {"sid": sid, "zone": zone})
    write_state(STATE, (Day(begin, finish, allowance, "network_only"),) * 7, {})


def restore(minutes):
    if not 1 <= minutes <= 120:
        raise ValueError("Choose 1–120 minutes of temporary network access.")
    write_json(OVERRIDE, {"until": int(time.time()) + minutes * 60})


class EnforcementService:
    def __init__(self, stop, *, stage=False):
        from .clock_windows import ScheduleClock
        from .filter_windows import ConnectionBlock

        self.stop = stop
        config = json.loads(CONFIG.read_text(encoding="utf-8"))
        self.sid = child_sid(config["sid"])
        self.child_name = config.get("child_name") or "Child’s PC"
        self.zone = config["zone"]
        self.clock = ScheduleClock(self.zone)
        self.weekly = stage and config.get("weekly") is True
        self.state_path = WEEKLY_STATE if self.weekly else STATE
        if not self.state_path.is_file():
            raise ValueError("The installed schedule is missing.")
        schedule, usage = read_state(self.state_path)
        self.meter = Meter(schedule, usage)
        self.saved = usage.copy()
        self.gate = NetworkGate()
        self.block = ConnectionBlock(self.sid)
        self.agent = None
        self.retry_agent = 0.0
        self.last_frame = -60.0
        self.last_attempt = -60.0
        self.network_error = None
        self.agent_error = None
        self.last_status = None
        self.status_write_failed = False
        self.status_retry_at = 0
        self.stage = ActiveTest(time.monotonic()) if stage and not self.weekly else None
        self.stage_sign_out = bool(self.stage) and config.get("sign_out") is True
        self.sign_out = SignOutCountdown()
        self.sign_out_attempt = None
        self.sign_out_error = None
        self.desktop_health = DesktopHealth()
        self.monitor_error = None
        self.helper_seen_at = 0.0
        self.desktop_checks = {}
        self.usage_error = None
        self.usage_retry_at = 0.0
        self.epoch = time.time()
        self.guard = ClockGuard(self.epoch, time.monotonic())
        self.clock_error = None
        self.sign_out_status = None
        self.kill_switch_logon = None
        self.blocked_at = None
        self.cutoff_delay = None
        self.block_notice_until = None
        self.notified_logon = None
        self.parent_notices = {}
        self.short_notice_until = 0
        self.last_notice = None
        self.meter_readings = {}
        self.events = EventLog(HEALTH.with_name(SERVICE_EVENTS_NAME))
        self.app_events = EventLog(HEALTH.with_name(FOREGROUND_EVENTS_NAME))
        self.last_foreground = None
        self.app_log_error = None
        self.app_log_retry_at = 0
        self.log_error = None
        self.weekly_revision = None
        self.weekly_error = None
        self.parent = ParentMailbox() if self.weekly else None
        self.activity = ActivityLog(HEALTH.with_name("activity.sqlite3"), self.sid) if self.weekly else None
        self.activity_error = None
        if self.parent:
            self.parent.report = self._activity_report
        self.sound_path = self.state_path.with_name("overlay-sound.json")
        self.overlay_sound = True
        self.sound_error = False
        if self.weekly:
            try:
                saved = json.loads(self.sound_path.read_text(encoding="utf-8"))
                if not isinstance(saved, dict) or type(saved.get("enabled")) is not bool:
                    raise ValueError("Invalid overlay sound preference")
                self.overlay_sound = saved["enabled"]
            except FileNotFoundError:
                pass
            except (OSError, ValueError, RecursionError):
                self.sound_error = True
        self.controls_path = self.state_path.with_name(CONTROLS_NAME)
        self.controls = read_parent_controls(self.controls_path, self.sid) if self.weekly else DayControls()
        self.request_retry_at = 0
        self.request_error = None
        self.dashboard = None
        self.dashboard_revision = None
        self.dashboard_error = None
        self.dashboard_check_at = 0.0

    def _activity_report(self, days):
        return self.activity.report(self.epoch, days, self.clock.at)

    def _activity_write(self, method, *args):
        try:
            method(*args)
            self.activity_error = None
        except (OSError, sqlite3.Error) as error:
            self.activity_error = str(error)
            self.activity.pending[:] = self.activity.pending[-1000:]

    def _refresh_dashboard(self, now):
        if now < self.dashboard_check_at:
            return
        self.dashboard_check_at = now + 2
        path = self.state_path.with_name(DASHBOARD_CONFIG_NAME)
        try:
            try:
                stat = path.stat()
                revision = stat.st_mtime_ns, stat.st_size
            except FileNotFoundError:
                revision = None
            if revision == self.dashboard_revision:
                return
            settings = load_dashboard_settings(path)
            if self.dashboard and settings and settings.enabled:
                credentials = self.dashboard.server.credentials
                previous = credentials.settings
                if (previous.address, previous.identity) == (settings.address, settings.identity):
                    credentials.replace_settings(settings)
                    self.dashboard_revision = revision
                    self.dashboard_error = None
                    return
            if self.dashboard:
                self.dashboard.close()
                self.dashboard = None
            if settings and settings.enabled:
                from .clock_windows import windows_time_zones
                from .lan_dashboard import RunningDashboard

                zones = sorted({zone.key for zone in windows_time_zones()}, key=str.casefold)
                self.dashboard = RunningDashboard(settings, path.parent, self.parent, zones)
            self.dashboard_revision = revision
            self.dashboard_error = None
        except (OSError, ValueError, ImportError) as error:
            if self.dashboard_error != str(error):
                self._event(self.clock.at(self.epoch), f"Could not start the LAN dashboard. {describe_error(error)}")
            self.dashboard_error = str(error)
            self.dashboard_check_at = now + 10

    def _save_controls(self, updated):
        write_parent_controls(self.controls_path, self.sid, updated)
        self.controls = updated
        self.request_error = None
        self.request_retry_at = 0

    def _update_requests(self, wall, now, minutes):
        """Only the child helper can propose a duration. All decisions come through ParentMailbox."""
        date = wall.date().isoformat()
        pending = self.controls.request
        updated = self.controls.for_date(date)
        if pending and self.controls.date != date:
            self._event(wall, "Extra-time request cancelled at the change of day.")
        elif pending and not pending.created <= self.epoch < pending.deadline:
            updated = replace(updated, request=None, retry_after=pending.deadline + EXPIRY_WAIT)
            self._event(wall, f"Extra-time request expired unanswered ({pending.minutes} minutes).")
            if self.epoch < updated.retry_after:
                self._queue_parent_notice("expired", wall, now)
        if updated.retry_after and self.epoch >= updated.retry_after:
            updated = replace(updated, retry_after=0)

        # Enforce the original deadline even if a file replacement needs a retry.
        cleanup = updated != self.controls and bool(pending or self.controls.retry_after)
        self.controls = updated
        if now < self.request_retry_at:
            return
        try:
            if cleanup or self.request_error:
                self._save_controls(updated)
            if (self.dashboard and type(minutes) is int and minutes in REQUEST_MINUTES
                    and not self._request_restriction()):
                self._save_controls(updated.ask(minutes, self.epoch))
                self._event(wall, f"{self.child_name} requested {minutes} extra minutes.")
        except OSError as error:
            if not self.request_error:
                self._event(wall, f"Could not save extra-time request state. {describe_error(error)}")
            self.request_error = "Cannot save extra-time requests. Check disk space and permissions."
            self.request_retry_at = now + 5

    def _request_restriction(self):
        if self.controls.stopped:
            return "Requests disabled"
        if self.controls.request:
            return "Awaiting parent’s response"
        if self.request_error:
            return "Save failed · Try later"
        if self.controls.retry_after > self.epoch:
            minutes, seconds = divmod(ceil(self.controls.retry_after - self.epoch), 60)
            return f"Try again in {minutes}:{seconds:02d}"
        if not self.dashboard:
            return "Dashboard offline"
        return ""

    def _dashboard_request(self, wall, day):
        pending = self.controls.request
        if not pending:
            return None
        closing = day.end * 60 - (wall.hour * 3600 + wall.minute * 60 + wall.second)
        return {
            "id": pending.id, "minutes": pending.minutes,
            "time": self.clock.at(pending.created).strftime("%H:%M"),
            "seconds_left": ceil(pending.deadline - self.epoch),
            "closing": day.end,
            "window_left": max(0, closing) if wall.hour * 60 + wall.minute >= day.start else 0,
        }

    def _parent_action(self, action, value, wall, now):
        if action == "schedule":
            from .clock_windows import ScheduleClock

            schedule, zone = value
            ScheduleClock(zone)
            write_weekly_settings(self.state_path.with_name(WEEKLY_SETTINGS_NAME), self.sid, schedule, zone)
            self._reload_weekly_settings()
            return "Weekly schedule saved."
        allowance = self.meter.schedule[wall.weekday()].allowance
        controls = self.controls.for_date(wall.date().isoformat())
        used = int(self.meter.usage.get(controls.date, 0))
        if action in ("approve", "decline"):
            updated = controls.decide(action, value, allowance=allowance, epoch=self.epoch, used=used)
        else:
            updated = controls.apply(action, value, allowance=allowance, epoch=int(self.epoch), used=used)
        # One atomic replacement commits both the decision and any allowance adjustment.
        self._save_controls(updated)
        if action == "decline":
            self._queue_parent_notice("declined", wall, now)
            self._event(wall, f"Parent declined the request for {controls.request.minutes} extra minutes.")
            return "Extra-time request declined."
        if action in ("adjust", "approve"):
            previous = controls.allowance_seconds(allowance)
            current = updated.allowance_seconds(allowance)
            added = max(0, current - max(used, previous))
            if added:
                self.meter.extend_allowance(controls.date, previous, current)
                self._activity_write(self.activity.parent_action, self.epoch, "grant", added / 60)
                self._queue_parent_notice("approved" if action == "approve" else "extra_time", wall, now, added)
            elif current < previous:
                self.parent_notices.pop("extra_time", None)
        elif action == "pause" and not controls.paused:
            self._activity_write(self.activity.parent_action, self.epoch, "pause")
            self._queue_parent_notice("lifted", wall, now)
        if action == "stop":
            if controls.request:
                self._event(wall, "Extra-time request cancelled by Kill Switch.")
            if not controls.stopped or controls.restore_until > self.epoch:
                self.kill_switch_logon = self.agent.logon if self.agent else None
                self.sign_out = SignOutCountdown()
            self._apply(True, now)
            self._event(wall, "Parent used Kill Switch. Child sign-out will follow a save warning.")
            network = "Internet cutoff active." if self.block.active else "Windows is retrying the Internet cutoff."
            return f"{network} Windows signs out the child after a save warning."
        if action in ("resume", "restore", "pause"):
            self.sign_out_attempt = self.sign_out_error = self.sign_out_status = None
            self.sign_out = SignOutCountdown()
        if not updated.stopped or action == "restore":
            self.kill_switch_logon = None
        if action == "approve":
            message = (f"Approved {controls.request.minutes} extra minutes. "
                       f"Today’s allowance is {duration_text(updated.allowance_seconds(allowance))}.")
            self._event(wall, "Parent dashboard. " + message)
            return message
        messages = {
            "adjust": f"Today’s allowance is {duration_text(updated.allowance_seconds(allowance))}. "
                      f"{duration_text(max(0, updated.allowance_seconds(allowance) - used))} remaining.",
            "pause": "Enforcement paused until local midnight.",
            "restore": f"Access restored for {duration_text(value * 60)}." if action == "restore" else "",
            "resume": "Weekly enforcement resumed.",
        }
        self._event(wall, f"Parent dashboard. {messages[action]}")
        return messages[action]

    def _queue_parent_notice(self, tone, wall, now, seconds=0):
        if self.agent is None:
            return
        recipient = self.agent.logon, wall.date().isoformat()
        previous = self.parent_notices.get(tone)
        if previous and previous[0] == recipient and previous[1] > now:
            seconds += previous[2]
        self.parent_notices[tone] = recipient, now + 30, seconds

    def _parent_notice(self, now, logon, reading, paused):
        if logon is None or now < self.short_notice_until:
            return None
        for tone, (recipient, expires, seconds) in tuple(self.parent_notices.items()):
            del self.parent_notices[tone]
            if recipient != (logon, reading.date) or now >= expires:
                continue
            if tone == "lifted" and not paused:
                continue
            if tone == "lifted":
                return Notice("Restrictions lifted until midnight", "A parent lifted your screen time restrictions.",
                              SHORT_NOTICE_SECONDS, tone=tone)
            if tone == "approved":
                return Notice("Request approved", f"{duration_text(seconds)} added. Today's closing time still applies.",
                              SHORT_NOTICE_SECONDS, tone=tone)
            if tone == "declined":
                return Notice("Request declined", "A parent declined your request for extra time.",
                              SHORT_NOTICE_SECONDS, tone=tone)
            if tone == "expired":
                return Notice("Request expired", "Your request expired without a response.",
                              SHORT_NOTICE_SECONDS, tone=tone)
            if not reading.remaining or reading.state == "parent_access":
                continue
            return Notice(f"{duration_text(seconds)} added", f"You have {duration_text(reading.remaining)} of active time left today.",
                          SHORT_NOTICE_SECONDS, tone=tone)
        return None

    def _run_parent_actions(self, now):
        for action, value, reply in self.parent.requests():
            if self.stop.is_set():
                reply.set_exception(OSError("The service is stopping."))
                continue
            try:
                reply.set_result(self._parent_action(action, value, self.clock.at(self.epoch), now))
            except (OSError, ValueError) as error:
                reply.set_exception(error)

    def _reload_weekly_settings(self):
        from .clock_windows import ScheduleClock

        path = self.state_path.with_name(WEEKLY_SETTINGS_NAME)
        try:
            stat = path.stat()
            revision = stat.st_mtime_ns, stat.st_size
            if revision == self.weekly_revision:
                return
            settings = read_weekly_settings(path, self.sid)
            if settings is not None:
                schedule, zone = settings
                if (schedule, zone) != (self.meter.schedule, self.zone):
                    if zone != self.zone:
                        self.clock = ScheduleClock(zone)
                        self.zone = zone
                    self.meter.update_schedule(schedule)
                    self._event(self.clock.at(self.epoch), "Parent saved weekly schedule changes.")
            self.weekly_revision = revision
            self.weekly_error = None
        except FileNotFoundError:
            return  # The prior version stored schedule settings with daily usage.
        except (OSError, ValueError) as error:
            if self.weekly_error != str(error):
                self._event(self.clock.at(self.epoch), f"Could not load the weekly schedule. {describe_error(error)}")
            self.weekly_error = str(error)

    def run(self):
        from .session_windows import SessionAgent, active_session, unlocked_child_logon

        completed = None
        if self.weekly:
            self._reload_weekly_settings()
        self._event(self.clock.at(self.epoch), "Weekly schedule started." if self.weekly else "Service started.")
        try:
            while not self.stop.is_set():
                now = time.monotonic()
                if self.weekly:
                    self._refresh_dashboard(now)
                if self.stage:
                    completed = self.stage.finish(now)
                    if completed:
                        break
                if self.agent:
                    if self.agent.session != active_session():
                        self._close_agent()
                    elif not self.agent.running():
                        self.agent_error = self.agent_error or "The child’s warning helper exited."
                        self._close_agent()
                if self.agent is None and now >= self.retry_agent:
                    self.retry_agent = now + 2
                    try:
                        candidate = SessionAgent(self.sid, DATA.parent)
                        if candidate.running():
                            self.agent = candidate
                            self.helper_seen_at = now
                        else:
                            candidate.close()
                    except OSError as error:
                        self.agent_error = str(error)
                packet = None
                if self.agent:
                    try:
                        packet = self.agent.read()
                        if packet is not None:
                            if packet.get("error"):
                                raise OSError(packet["error"])
                            self.agent_error = None
                            self.helper_seen_at = now
                            checks = packet.get("checks")
                            if isinstance(checks, dict) and all(
                                isinstance(k, str) and len(k) <= 64 and isinstance(v, str) and len(v) <= 64
                                for k, v in checks.items()
                            ):
                                self.desktop_checks = checks
                            presented = packet.get("presented")
                            if isinstance(presented, str) and 0 < len(presented) <= 160:
                                foreground = self.last_status.get("foreground") if self.last_status else None
                                where = f" over {foreground}" if foreground else ""
                                self._event(self.clock.at(self.epoch), f"Desktop overlay submitted{where}. {presented}")
                            reply = self._frame(now, Signals(**packet["signals"]), packet.get("closed"), True,
                                                request_minutes=packet.get("request_minutes"),
                                                overlay_sound=packet.get("overlay_sound"))
                            if self.weekly:
                                # Only the public file identifier is needed for an access probe.
                                reply["check_identity"] = self.dashboard.server.credentials.settings.identity if self.dashboard else ""
                            self.agent.channel.write(reply)
                    except (OSError, KeyError, ValueError, TypeError) as error:
                        self.agent_error = str(error)
                        self._close_agent()
                if self.agent and packet is None and now - self.helper_seen_at > 12:
                    self.agent_error = "The desktop helper stopped responding. Reconnecting."
                    self._close_agent()
                    self.retry_agent = now + 2
                if packet is None and now - self.last_frame >= (2.5 if self.agent else 1.0):
                    missing_logon = None
                    if self.weekly:
                        try:
                            missing_logon = unlocked_child_logon(self.sid)
                        except OSError as error:
                            self.agent_error = f"Cannot verify the active desktop. {describe_error(error)}"
                    self._frame(now, Signals(online=False), None, False, missing_logon=missing_logon)
                self.stop.wait(0.1)
        finally:
            try:
                if self.dashboard:
                    self.dashboard.close()
            finally:
                try:
                    self._close_agent()
                finally:
                    self.block.close()
            if self.stage or self.weekly:
                try:
                    write_json(HEALTH, (self.last_status or {}) | {
                        "stage": completed or "stopped", "network": "available",
                    }, retry_replace=True)
                except OSError as error:
                    self._event(self.clock.at(self.epoch), f"Could not publish the final Admin status. {error}")
            self._checkpoint(time.monotonic(), self.clock.at(self.epoch), final=True)
            if self.activity:
                self._activity_write(self.activity.flush, self.epoch)
            self._event(self.clock.at(self.epoch), "Service stopped. Network rules released.")

    def _close_agent(self):
        if self.agent:
            self.agent.close()
            self.agent = None

    def _override(self):
        try:
            until = json.loads(OVERRIDE.read_text(encoding="utf-8"))["until"]
            return until if type(until) is int and self.epoch < until <= self.epoch + 7200 else None
        except (OSError, ValueError, KeyError, TypeError):
            return None

    def _apply(self, should_block, now):
        if self.block.active == should_block:
            self.network_error = None
            return
        if self.network_error and now - self.last_attempt < 3:
            return
        self.last_attempt = now
        try:
            if should_block:
                self.block.start()
            else:
                self.block.close()
            self.network_error = None
        except OSError as error:
            self.network_error = str(error)

    def _event(self, wall, message=None):
        try:
            if message is None:
                self.events.rotate(wall)
            else:
                self.events.write(wall, message)
            self.log_error = None
        except OSError as error:
            self.log_error = str(error)

    def _checkpoint(self, now, wall, *, final=False):
        if self.meter.usage == self.saved or (not final and now < self.usage_retry_at):
            return
        try:
            write_state(self.state_path, self.meter.schedule, self.meter.usage)
        except OSError as error:
            if not self.usage_error:
                self._event(wall, f"Could not save usage. Will retry. {describe_error(error)}")
            self.usage_error = "Usage is in memory only. Check disk space and permissions before restarting."
            self.usage_retry_at = now + 3
        else:
            if self.usage_error:
                self._event(wall, "Usage saved again. The pending balance was recorded.")
            self.usage_error = None
            self.saved = self.meter.usage.copy()

    def _request_sign_out(self, now, wall):
        attempt = self.sign_out_attempt
        if attempt.count:
            self._event(wall, f"Retrying sign-out for the same child login (attempt {attempt.count + 1} of 3).")
        try:
            accepted = self.agent.request_logoff(self.sid)
        except OSError as error:
            accepted = False
            self.sign_out_error = f"Windows sign-out failed. Checking the child session. {describe_error(error)}"
            self.sign_out_status = self.sign_out_error
        else:
            self.sign_out_error = None
            if accepted:
                self.sign_out_status = "Windows accepted the sign-out request for the child."
            else:
                # The helper or console changed during the final identity check.
                # Keep the retry budget, but require a fresh warning before retrying.
                attempt.needs_warning = True
                self.sign_out_status = "Windows desktop changed. Checking the original child session."
        attempt.requested(now, accepted)
        self._event(wall, self.sign_out_status)

    def _verify_sign_out(self, now, wall, logon, required, continuous):
        attempt = self.sign_out_attempt
        if not attempt:
            return
        changed = logon is not None and logon != attempt.logon
        if changed or not required:
            # A new login can arrive between probes. Never retry against it.
            if changed:
                self._event(wall, "Child login changed during sign-out verification. Previous retries cancelled.")
            self.sign_out_attempt = self.sign_out_error = None
            if not self.stage_sign_out:  # The one-shot trial retains its final result.
                self.sign_out_status = None
            return
        if not continuous or logon is None:
            attempt.needs_warning = True
        if now < attempt.check_at:
            return
        from .session_windows import session_logon

        try:
            current = session_logon(attempt.session, self.sid)
        except OSError as error:
            from .session_windows import session_exists

            # A failed token lookup alone cannot prove that the session ended.
            detail = describe_error(error)
            try:
                gone = not session_exists(attempt.session)
            except OSError as probe_error:
                gone = False
                detail += f" Session list unavailable. {describe_error(probe_error)}"
            if not gone:
                if not attempt.uncertain:
                    self._event(wall, f"Sign-out verification pending. Retrying. {detail}")
                if attempt.inconclusive(now) and not self.sign_out_error:
                    self.sign_out_error = "Windows could not confirm sign-out after 15 seconds. Check the child’s PC."
                    self._event(wall, f"{self.sign_out_error} {detail}")
                return
            self._event(wall, f"Original session absent from Windows session list. {detail}")
            current = None
        if attempt.uncertain and not attempt.failed and current == attempt.logon:
            self._event(wall, "Verification resumed. The original child login is still present.")
            self.sign_out_error = None
            self.sign_out_status = "Windows still reports the original child login."
        decision = attempt.check(now, current)
        if decision == "complete":
            self.sign_out_attempt = self.sign_out_error = None
            self.sign_out_status = "Windows confirmed the child session ended."
            self._event(wall, self.sign_out_status)
            return True
        elif decision == "failed":
            self.sign_out_error = "Windows could not end the child session after three attempts. Check the PC."
            self.sign_out_status = self.sign_out_error
            self._event(wall, self.sign_out_error)
        elif decision == "retry" and logon == attempt.logon and not self.stop.is_set():
            if attempt.needs_warning:
                # A child returning from sleep must see another full warning.
                return
            self._request_sign_out(now, wall)

    def _foreground_app(self, wall, now, signals, connected):
        """Observe focus independently of the active-time meter. No paths or window titles."""
        name = ""
        if connected and signals.online and signals.window and signals.pid and signals.foreground:
            name = " ".join(signals.foreground.replace("\\", "/").split("/")[-1].split())[:255]
        if not self.weekly or now < self.app_log_retry_at:
            return name
        try:
            self.app_events.rotate(wall)
            # Window changes within the same app and the child tray do not
            # count as app switches. A new Windows logon gets a fresh entry.
            key = (wall.date(), self.agent.logon if self.agent else None, name.casefold())
            if name and key != self.last_foreground:
                self.app_events.write(wall, f"Foreground app · {name}")
                self.last_foreground = key
            self.app_log_error = None
        except OSError as error:
            if not self.app_log_error:
                self._event(wall, f"Could not save foreground app changes. Will retry. {describe_error(error)}")
            self.app_log_error = "Could not save app changes. Check disk space and permissions."
            self.app_log_retry_at = now + 5
        return name

    def _record_meter(self, wall, reading, signals):
        if not reading.foreground or reading.state in ("outside_hours", "allowance_used"):
            return
        key = reading.foreground, reading.state
        sample = {
            "app": reading.foreground,
            "state": reading.state,
            "keyboard": reading.keyboard_recent,
            "mouse": reading.mouse_recent,
            "controller": reading.controller_recent if signals.controller_connected else None,
            "gpu_active": None if reading.gpu is None else signals.gpu > 0,
            "remaining": reading.remaining,
        }
        if key == next(reversed(self.meter_readings), None):
            previous = self.meter_readings[key]
            if all(previous[field] == value for field, value in sample.items()):
                return
        self.meter_readings.pop(key, None)
        self.meter_readings[key] = sample | {"time": wall.strftime("%H:%M:%S")}
        if len(self.meter_readings) > 6:
            del self.meter_readings[next(iter(self.meter_readings))]

    def _set_overlay_sound(self, enabled):
        # One boolean for this installation, independent of daily policy and requests.
        if type(enabled) is not bool or enabled == self.overlay_sound and not self.sound_error:
            return
        try:
            write_json(self.sound_path, {"enabled": enabled}, retry_replace=True)
        except OSError as error:
            if not self.sound_error:
                self._event(self.clock.at(self.epoch), f"Could not save overlay sound. {describe_error(error)}")
            self.sound_error = True
        else:
            self.overlay_sound = enabled
            self.sound_error = False

    def _frame(self, now, signals, closed_window, connected, *, missing_logon=None, request_minutes=None,
               overlay_sound=None):
        continuous = now - self.last_frame <= 3
        self.last_frame = now
        previous_suspect = self.guard.suspect
        self.epoch = self.guard.sample(time.time(), now)
        if previous_suspect != self.guard.suspect:
            self.clock_error = ("PC clock changed unexpectedly. Using elapsed time. Check Windows date and time."
                                if self.guard.suspect else None)
            self._event(self.clock.at(self.epoch), self.clock_error or "The PC clock is consistent again.")
        was_blocked = self.block.active
        if self.weekly:
            self._reload_weekly_settings()
            if connected and overlay_sound is not None:
                self._set_overlay_sound(overlay_sound)
            self._update_requests(self.clock.at(self.epoch), now, request_minutes if connected else None)
            self._run_parent_actions(now)
        wall = self.clock.at(self.epoch)
        self._event(wall)
        foreground = self._foreground_app(wall, now, signals, connected)
        day = self.meter.schedule[wall.weekday()]
        self.controls = self.controls.for_date(wall.date().isoformat())
        override = self._override() if not self.weekly else None
        if self.epoch < self.controls.restore_until <= self.epoch + 7200:
            override = self.controls.restore_until
        forced = self.controls.stopped and not override
        paused = self.controls.paused and not override
        allowance = self.controls.allowance_seconds(day.allowance)
        lost = self.desktop_health.observe(now, missing_logon if not connected and self.weekly else None)
        if lost != bool(self.monitor_error):
            self.monitor_error = ("Activity monitor unavailable on the child’s unlocked desktop. Check the PC."
                                  if lost else None)
            self._event(wall, self.monitor_error or "The temporary monitoring restriction ended.")
        date = wall.date().isoformat()
        used_before = self.meter.usage.get(date, 0)
        reading = self.meter.sample(
            wall, now, signals, notice_ready=connected and bool(signals.window), allowance_seconds=allowance,
            # A grant can cross the 5 or 10 minute threshold. Show its confirmation
            # first, then let the meter re-evaluate the warning on the new balance.
            # Expiry and mandatory sign-out countdowns always take priority.
            advance_ready=not self.weekly or (now >= self.short_notice_until and "approved" not in self.parent_notices),
            suspended=self.weekly and (forced or paused or bool(override)),
        )
        if self.activity:
            self._activity_write(
                self.activity.observe, self.epoch, self.meter.usage.get(date, 0) - used_before,
                reading.foreground, connected and bool(signals.window) and reading.state == "afk",
            )
        if connected and (self.stage or self.weekly):
            self._record_meter(wall, reading, signals)
        self._checkpoint(now, wall)
        minute_of_day = wall.hour * 60 + wall.minute
        before_open = minute_of_day < day.start
        if (not self.weekly and not self.stage_sign_out and before_open and not override
                and not self.gate.cut and last_day_exhausted(wall, self.meter.schedule, self.saved)):
            self.gate.cut = True
            self.gate.day = (wall.date() - timedelta(days=1)).isoformat()
        closed = tuple(closed_window) if closed_window else None
        exhausted = reading.state == "allowance_used" and not override
        curfew = self.weekly and not (override or paused) and (before_open or minute_of_day >= day.end)
        combined = self.weekly and day.mode == "network_then_sign_out"
        direct = exhausted and (self.stage_sign_out or (self.weekly and day.mode == "sign_out"))
        if curfew or direct or forced:
            self.gate.reset()
            should_block, network_notice = curfew or forced, None
        else:
            should_block, network_notice = self.gate.step(
                wall, now, reading, day, signals, closed, bool(override) or paused, combined=combined,
            )
        if lost and not (paused or override):
            should_block = True
        logon = self.agent.logon if connected and signals.window and self.agent else None
        earliest = now if curfew or direct or forced else None
        if combined and exhausted and self.blocked_at is not None:
            earliest = self.blocked_at + OFFLINE_BEFORE_SIGN_OUT if self.gate.target else now
        if self._verify_sign_out(now, wall, logon, earliest is not None, continuous):
            logon = None  # Ignore a last in-flight packet from the ended session.
        waiting = self.sign_out_attempt
        if waiting and (waiting.uncertain or not waiting.needs_warning or waiting.failed or now < waiting.retry_at):
            logon = None
        if self.weekly and logon is not None and self.notified_logon not in (None, logon):
            self._event(wall, "New child login detected.")
        if self.stage_sign_out and self.sign_out_status:
            logon = None
        previous_deadline = self.sign_out.deadline
        kill_warning = forced and logon is not None and logon == self.kill_switch_logon
        sign_out_at = self.sign_out.step(now, logon, earliest, warning=KILL_SWITCH_WARNING if kill_warning else SIGN_OUT_WARNING)
        if sign_out_at is not None and sign_out_at != previous_deadline:
            self.sign_out_status = None
            reason = "Parent ended session" if forced else "Outside allowed hours" if curfew else "Daily allowance used"
            action = "Retry for same login" if waiting else "Final sign-out countdown"
            self._event(wall, f"{action} queued. {reason}.")
        sign_out_due = sign_out_at is not None and now >= sign_out_at
        if self.stage_sign_out and exhausted:
            should_block = self.block.active or sign_out_due
        previous_error = self.network_error
        self._apply(should_block, now)
        if self.network_error and self.network_error != previous_error:
            self._event(wall, f"Network rule error. {self.network_error}")
        notice = reading.notice
        if not self.weekly and reading.state == "outside_hours" and notice:
            notice = Notice(notice.title, "Allowed hours ended. Internet access is restricted.", SHORT_NOTICE_SECONDS)
        if reading.state == "allowance_used":
            # Use the service’s authoritative save-grace/cutoff state.
            notice = network_notice if not should_block else None
        elif notice and (self.stage_sign_out or (self.weekly and day.mode == "sign_out")):
            notice = replace(notice, detail="Save soon. A final countdown comes before sign-out.")
        if self.block.active and not was_blocked:
            started = time.monotonic()
            self.blocked_at = started
            self._event(wall, "Network cutoff applied.")
            self.block_notice_until = started + SHORT_NOTICE_SECONDS
            if self.stage:
                self.stage.blocked(started)
                if self.gate.target:
                    self.cutoff_delay = max(0, round(started - (self.gate.deadline - SAVE_GRACE)))
        elif was_blocked and not self.block.active:
            self.blocked_at = None
            self._event(wall, "Network access restored.")
            self.block_notice_until = None
            notice = Notice("Network access restored", "App connections can resume.", SHORT_NOTICE_SECONDS)
        if connected and self.block_notice_until is not None:
            if now < self.block_notice_until:
                notice = Notice("Network access paused", "A parent can restore access.", SHORT_NOTICE_SECONDS, blocked=True)
            self.block_notice_until = None
        if self.weekly and logon is not None and logon != self.notified_logon:
            self.notified_logon = logon
            self.short_notice_until = 0
            if self.block.active and sign_out_at is None:
                notice = Notice("Internet access is paused", "A parent can restore access.", SHORT_NOTICE_SECONDS, tone="cutoff")
        if sign_out_due and (not self.stage_sign_out or self.block.active) and not self.stop.is_set():
            if self.sign_out_attempt is None:
                self.sign_out_attempt = SignOutAttempt(logon, self.agent.session)
            self.sign_out_attempt.needs_warning = False
            self._request_sign_out(now, wall)
            sign_out_at = self.sign_out.step(now, None, None)
        phase = "blocked" if self.block.active else "save_grace" if self.gate.target and not should_block else "available"
        if self.network_error:
            phase = "error"
        grace_deadline = self.gate.deadline if phase == "save_grace" else None
        if self.weekly and sign_out_at is None and grace_deadline is None:
            if notice is None or notice.title == "Network access restored":
                notice = self._parent_notice(now, logon, reading, paused) or notice
        if notice and connected:
            self.last_notice = notice.title
            if sign_out_at is None:
                if self.weekly and not notice.until_closed:
                    self.short_notice_until = now + notice.seconds
                self._event(wall, f"Warning queued. {notice.title}")
        if reading.state != (self.last_status or {}).get("state"):
            if reading.state == "allowance_used":
                self._event(wall, "Daily allowance used.")
            elif reading.state == "outside_hours":
                self._event(wall, "Outside allowed hours.")
        alerts = [msg for msg in (self.sign_out_error, self.monitor_error, self.usage_error, self.clock_error,
                                  self.weekly_error, self.activity_error, self.app_log_error, self.request_error) if msg]
        status = reading.dashboard() | {
            "alerts": alerts,
            "desktop_checks": self.desktop_checks,
            "network": phase,
            "time_zone": self.zone,
            "meter_readings": list(self.meter_readings.values()),
            "grace_seconds": max(0, ceil(grace_deadline - now)) if grace_deadline is not None else 0,
            "telemetry_connected": connected,
            "service_pid": os.getpid(),
            "session_helper_pid": self.agent.process.pid if self.agent else None,
            "restore_until_epoch": override,
            "network_error": self.network_error,
            "agent_error": self.agent_error,
            "last_warning_sent": self.last_notice,
            "log_error": self.log_error,
            "sign_out_status": self.sign_out_status,
            "sign_out_seconds": max(0, ceil(sign_out_at - now)) if sign_out_at is not None else None,
        }
        if self.stage:
            status["stage"] = "running"
            status["cutoff_seconds"] = max(0, ceil((self.stage.restore_at or now) - max(now, time.monotonic())))
            status["cutoff_delay"] = self.cutoff_delay
        if self.weekly:
            status["stage"] = "weekly"
            status["live_weekly_settings"] = True
            status["weekly_error"] = self.weekly_error
            status["dashboard_url"] = self.dashboard.server.origin if self.dashboard else None
            status["dashboard_error"] = self.dashboard_error
            self.parent.snapshot = {
                "device": os.environ.get("COMPUTERNAME", "Screen Time PC"),
                "child_name": self.child_name,
                "time_request": self._dashboard_request(wall, day),
                "date": reading.date,
                "remaining": reading.remaining,
                "used": reading.used,
                "allowance": allowance / 60,
                "allowance_seconds": allowance,
                "alerts": alerts,
                "stop_after_restore": bool(override and self.controls.stopped),
                "state": reading.state,
                "network": phase,
                "network_error": self.network_error,
                "child_connected": connected,
                "foreground": foreground,
                "activity_error": self.activity_error,
                "sign_out_status": self.sign_out_status,
                "verifying_sign_out": self.sign_out_attempt is not None and sign_out_at is None,
                "paused": paused,
                "stopped": forced,
                "restore_until": override,
                "time_zone": self.zone,
                "schedule": [asdict(day) for day in self.meter.schedule],
                "weekday_order": weekday_order(self.zone),
            }
        previous_status, self.last_status = self.last_status, status
        if now >= self.status_retry_at and (status != previous_status or self.status_write_failed):
            try:
                write_json(HEALTH, status, retry_replace=True)
            except OSError as error:
                if not self.status_write_failed:
                    self._event(wall, f"Could not refresh Admin status. {error}")
                self.status_write_failed = True
                self.status_retry_at = now + 1
            else:
                self.status_write_failed = False
        reply = {
            "state": reading.state,
            "target": self.gate.target if grace_deadline is not None else None,
            "grace_deadline": grace_deadline,
            "sign_out_deadline": sign_out_at,
            "sign_out_reason": ("curfew" if curfew else "parent" if forced else None) if sign_out_at is not None else None,
            "notice": asdict(notice) if notice else None,
        }
        if self.weekly and connected:
            # Explicitly project the child's view. Never forward the parent dashboard
            # snapshot, machine identifiers, activity history, credentials or errors.
            reply["tray"] = {
                "name": self.child_name[:32], "today": reading.weekday,
                "request_status": self._request_restriction(),
                "overlay_sound": self.overlay_sound, "sound_error": self.sound_error,
                "remaining": reading.remaining, "used": reading.used, "allowance": allowance,
                "curfew_in": reading.curfew_in, "network": phase, "paused": paused, "stopped": forced,
                "restore_in": max(0, ceil(override - self.epoch)) if override else 0,
                "week": [(i, self.parent.snapshot["schedule"][i]) for i in weekday_order(self.zone)],
            }
        return reply


def dispatch(*, stage=False):
    import ctypes as c
    from ctypes import wintypes as w
    from .filter_windows import ADVAPI
    from .windows import bind

    main_type = c.WINFUNCTYPE(None, w.DWORD, c.POINTER(w.LPWSTR))
    control_type = c.WINFUNCTYPE(w.DWORD, w.DWORD, w.DWORD, w.LPVOID, w.LPVOID)

    class TableEntry(c.Structure):
        _fields_ = [("name", w.LPWSTR), ("main", main_type)]

    class Status(c.Structure):
        _fields_ = [
            ("kind", w.DWORD), ("state", w.DWORD), ("accepted", w.DWORD), ("exit", w.DWORD),
            ("service_exit", w.DWORD), ("checkpoint", w.DWORD), ("hint", w.DWORD),
        ]

    start = bind(ADVAPI, "StartServiceCtrlDispatcherW", w.BOOL, c.POINTER(TableEntry))
    register = bind(ADVAPI, "RegisterServiceCtrlHandlerExW", w.HANDLE, w.LPCWSTR, control_type, w.LPVOID)
    report = bind(ADVAPI, "SetServiceStatus", w.BOOL, w.HANDLE, c.POINTER(Status))
    name = STAGE_NAME if stage else NAME

    @main_type
    def service_main(argc, argv):
        stop = Event()

        @control_type
        def control(code, event_type, event_data, context):
            if code in (1, 5):
                stop.set()
            return 0

        status_handle = register(name, control, None)
        if not status_handle:
            return
        report(status_handle, c.byref(Status(0x10, 2, 0, 0, 0, 1, 6000)))
        failure = 0
        service = None
        try:
            service = EnforcementService(stop, stage=stage)
            report(status_handle, c.byref(Status(0x10, 4, 5, 0, 0, 0, 0)))
            service.run()
        except Exception as error:
            failure = 1064
            wall = datetime.now()
            if service is not None:
                try:
                    wall = service.clock.now()
                except (OSError, ValueError):
                    pass
            try:
                EventLog(HEALTH.with_name(SERVICE_EVENTS_NAME)).write(
                    wall, f"Windows service terminated with an error. {describe_error(error)}",
                )
            except (OSError, ValueError):
                pass
            try:
                write_json(HEALTH, {"service_error": str(error)}, retry_replace=True)
            except OSError:
                pass
        report(status_handle, c.byref(Status(0x10, 1, 0, failure, 0, 0, 0)))

    table = (TableEntry * 2)(TableEntry(name, service_main), TableEntry())
    if not start(table):
        raise c.WinError(c.get_last_error())


def main():
    parser = ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    setup = commands.add_parser("prepare")
    setup.add_argument("sid")
    setup.add_argument("start")
    setup.add_argument("end")
    setup.add_argument("allowance", type=int)
    setup.add_argument("zone")
    reopen = commands.add_parser("restore")
    reopen.add_argument("minutes", type=int)
    commands.add_parser("run")
    commands.add_parser("run-stage")
    commands.add_parser("status")
    commands.add_parser("probe")
    commands.add_parser("recovery")
    args = parser.parse_args()
    if args.command == "prepare":
        from .clock_windows import ScheduleClock

        ScheduleClock(args.zone)
        prepare(args.sid, args.start, args.end, args.allowance, args.zone)
    elif args.command == "restore":
        restore(args.minutes)
    elif args.command == "status":
        print(HEALTH.read_text(encoding="utf-8"))
    elif args.command == "probe":
        from .filter_windows import ConnectionBlock

        # Test filter creation using a SID outside any real local account domain.
        block = ConnectionBlock("S-1-5-21-0-0-0-60000")
        try:
            block.start()
        finally:
            block.close()
    elif args.command == "recovery":
        from .recovery_windows import configure_restarts

        configure_restarts(NAME)
    else:
        dispatch(stage=args.command == "run-stage")


if __name__ == "__main__":
    main()
