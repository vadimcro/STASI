# Project: STASI
# Date: 2026-12-22
# Author: Vadim K.Riez

"""Retired observe-only and network trials, retained for development tests only."""
from dataclasses import asdict, dataclass
from datetime import datetime
from math import ceil
from threading import Lock

from .model import Meter, parse_schedule
from .staging import BLOCK_PERIOD
from .storage import read_state, write_state

COUNTDOWN = 5 * 60


class Pilot:
    def __init__(self, path):
        schedule, usage = read_state(path)
        self.meter = Meter(schedule, usage)
        self.path = path
        self.lock = Lock()
        self.reading = None
        self.preview_pending = False
        self.saved = dict(usage)
        self.last_save = 0.0
        self.storage_error = None

    def snapshot(self):
        with self.lock:
            return {
                "schedule": [asdict(day) for day in self.meter.schedule],
                "reading": self.reading.dashboard() if self.reading else None,
                "storage_error": self.storage_error,
            }

    def set_schedule(self, payload):
        schedule = parse_schedule(payload)
        with self.lock:
            write_state(self.path, schedule, self.meter.usage)
            self.meter.update_schedule(schedule)
            self.saved = dict(self.meter.usage)
            self.storage_error = None

    def request_preview(self):
        with self.lock:
            self.preview_pending = True

    def take_preview(self):
        with self.lock:
            pending = self.preview_pending
            self.preview_pending = False
            return pending

    def sample(self, elapsed, signals):
        with self.lock:
            self.reading = self.meter.sample(datetime.now(), elapsed, signals)
            if elapsed - self.last_save >= 5:
                self._checkpoint()
                self.last_save = elapsed
            return self.reading

    def _checkpoint(self):
        if self.saved != self.meter.usage:
            try:
                write_state(self.path, self.meter.schedule, self.meter.usage)
                self.saved = dict(self.meter.usage)
                self.storage_error = None
            except OSError:
                self.storage_error = "Usage could not be saved to disk. The current balance is still in memory."

    def close(self):
        with self.lock:
            self._checkpoint()


@dataclass(frozen=True)
class TrialStatus:
    phase: str
    seconds: int = 0
    error: str = ""


class NetworkTrial:
    def __init__(self, block_factory):
        self.block_factory = block_factory
        self.block = None
        self.cutoff = 0
        self.release_at = 0
        self.status = TrialStatus("ready")

    def start(self, sid, now):
        self.stop()
        self.block = self.block_factory(sid)
        self.cutoff = now + COUNTDOWN
        self.release_at = self.cutoff + BLOCK_PERIOD
        self.status = TrialStatus("countdown", COUNTDOWN)

    def update(self, now):
        if self.status.phase == "countdown":
            if now >= self.release_at:
                self.stop("missed")
            elif now >= self.cutoff:
                try:
                    self.block.start()
                except OSError as error:
                    self.status = TrialStatus("error", error=str(error))
                else:
                    self.status = TrialStatus("blocked", ceil(self.release_at - now))
            else:
                self.status = TrialStatus("countdown", ceil(self.cutoff - now))
        elif self.status.phase == "blocked":
            if now >= self.release_at:
                self.stop("complete")
            else:
                self.status = TrialStatus("blocked", ceil(self.release_at - now))
        return self.status

    def stop(self, phase="stopped"):
        if self.block:
            self.block.close()
            self.block = None
        self.status = TrialStatus(phase)
