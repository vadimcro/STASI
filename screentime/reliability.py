# Project: STASI
# Date: 2026-12-22
# Author: Vadim K.Riez

"""Service decisions that can be tested without touching a Windows session."""
from dataclasses import dataclass


@dataclass
class ClockGuard:
    # Compare UTC seconds BEFORE converting to the configured time zone. A
    # local daylight-saving transition must never look like a clock change.
    epoch: float
    elapsed: float
    suspect: bool = False

    def sample(self, epoch, elapsed):
        expected = self.epoch + (elapsed - self.elapsed)
        self.suspect = abs(epoch - expected) > 90
        if self.suspect:
            return expected
        # Re-anchor occasionally to accommodate normal oscillator drift.
        if elapsed - self.elapsed >= 3600:
            self.epoch, self.elapsed = epoch, elapsed
        return epoch


@dataclass
class DesktopHealth:
    missing_logon: int | None = None
    since: float = 0
    last_check: float = 0
    restricted: bool = False

    def observe(self, now, missing_logon):
        # Only consecutive observations of the SAME unlocked child console
        # count. Lock, sleep, account switches and positive contact reset it.
        if missing_logon != self.missing_logon or now - self.last_check > 5:
            self.since = now
        self.missing_logon = missing_logon
        self.last_check = now
        self.restricted = missing_logon is not None and now - self.since >= 30
        return self.restricted


@dataclass
class SignOutAttempt:
    logon: int
    session: int
    count: int = 0
    check_at: float = 0
    retry_at: float = 0
    failed: bool = False
    needs_warning: bool = False
    verify_by: float = 0
    uncertain: bool = False

    def requested(self, now, accepted):
        self.count += 1
        self.check_at = now + 1
        self.retry_at = now + (10 if accepted else 5)
        self.verify_by = now + 15
        self.uncertain = False

    def inconclusive(self, now):
        self.uncertain = True
        if now < self.verify_by:
            self.check_at = min(now + 2, self.verify_by)
            return False
        self.check_at = now + 5
        return True

    def check(self, now, current_logon):
        self.uncertain = False
        self.check_at = now + 2
        if current_logon != self.logon:
            return "complete"
        if now < self.retry_at or self.failed:
            return "wait"
        if self.count >= 3:
            self.failed = True
            return "failed"
        return "retry"
