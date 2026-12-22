# Project: STASI
# Date: 2026-12-22
# Author: Vadim K.Riez

"""Decision logic for allowance enforcement."""
from dataclasses import dataclass
from datetime import timedelta
import re

from .model import Notice, SAVE_GRACE, SHORT_NOTICE_SECONDS

SID_PATTERN = re.compile(r"S-1-5-21-(?:[0-9]{1,10}-){3}[0-9]{1,10}\Z")
SIGN_OUT_WARNING = 60
OFFLINE_BEFORE_SIGN_OUT = 600
KILL_SWITCH_WARNING = 25


def child_sid(value):
    if not isinstance(value, str) or not SID_PATTERN.fullmatch(value) or int(value.split("-")[-1]) < 1000:
        raise ValueError("Select the SID of the child's existing standard Windows account.")
    return value


@dataclass
class NetworkGate:
    deadline: float | None = None
    target: tuple[int, int] | None = None
    day: str | None = None
    cut: bool = False

    def step(self, wall, elapsed, reading, day, signals, closed_window, restored, *, combined=False):
        today = wall.date().isoformat()
        if restored:
            self.reset()
            return False, None
        before_open = wall.hour * 60 + wall.minute < day.start
        if self.day is not None and self.day != today and not (self.cut and before_open):
            self.reset()
        if self.cut and before_open:
            return True, None
        if reading.remaining > 0 or (day.mode != "network_only" and not combined):
            self.reset()
            return False, None
        if before_open:
            return False, None

        if self.deadline is None and not self.cut:
            self.day = today
            if reading.notice and reading.notice.until_closed and signals.window and signals.pid:
                self.target = signals.window, signals.pid
                self.deadline = elapsed + SAVE_GRACE
                return False, Notice("Active time is up", "Save and close this app to start the cutoff.", SAVE_GRACE, True)
            self.deadline = elapsed
        closed_target = self.target is not None and closed_window == self.target
        if self.cut or elapsed >= self.deadline or closed_target:
            first = not self.cut
            self.cut = True
            notice = Notice("Network access paused", "A parent can restore access.", SHORT_NOTICE_SECONDS, blocked=True) if first else None
            return True, notice
        return False, None

    def reset(self):
        self.deadline = self.target = self.day = None
        self.cut = False


@dataclass
class SignOutCountdown:
    """Give each active logon a full warning before requesting its sign-out."""

    logon: int | None = None
    deadline: float | None = None
    last_seen: float | None = None

    def step(self, now, logon, earliest, *, warning=SIGN_OUT_WARNING):
        if logon is None or earliest is None or now < earliest - warning:
            self.logon = self.deadline = self.last_seen = None
        else:
            if self.logon != logon or self.last_seen is None or now - self.last_seen > 3:
                self.logon = logon
                self.deadline = max(earliest, now + warning)
            self.last_seen = now
        return self.deadline


def last_day_exhausted(wall, schedule, usage):
    yesterday = wall.date() - timedelta(days=1)
    day = schedule[yesterday.weekday()]
    used = usage.get(yesterday.isoformat())
    return day.mode == "network_only" and used is not None and used >= day.allowance * 60
