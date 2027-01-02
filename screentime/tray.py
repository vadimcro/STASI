# Project: STASI
# Date: 2026-12-28
# Author: Vadim K.Riez

"""The child can ask for extra minutes. Only the service measures time or decides access."""
from dataclasses import dataclass
from math import ceil
from threading import Event, Thread
from queue import Empty, Full, Queue

from .model import DAYS
from .parent_controls import REQUEST_MINUTES


CHILD_TITLE = "SCREEN TIME"
MODES = {"network_only": "Internet off", "network_then_sign_out": "Off + sign out",
         "sign_out": "Sign out"}
NETWORK = {"available": "Available", "blocked": "Paused", "save_grace": "Save now",
           "error": "Check with parent"}
COLORS = {"green": "#228159", "yellow": "#e6ae14", "orange": "#e57b22", "red": "#c83944",
          "blue": "#2477c8", "grey": "#74848c"}


def clock(seconds):
    minutes, seconds = divmod(seconds, 60)
    hours, minutes = divmod(minutes, 60)
    return f"{hours:02d}:{minutes:02d}:{seconds:02d}"


def hours(minutes):
    return f"{minutes // 60:02d}:{minutes % 60:02d}"


def duration(minutes):
    h, m = divmod(minutes, 60)
    return f"{h}h {m}m" if h and m else f"{h}h" if h else f"{m}m"


@dataclass(frozen=True)
class TrayView:
    name: str
    today: str
    remaining: str
    used: str
    allowance: str
    fraction: float
    status: str
    color: str
    internet: str
    week: tuple
    request_status: str
    overlay_sound: bool
    sound_error: bool

    @property
    def schedule(self):
        return next(row for row in self.week if row[0] == self.today)

    @property
    def tooltip(self):
        return f"{CHILD_TITLE} · {self.remaining} active time left\n{self.status} · Hours {self.schedule[1]}"


def _condition(packet, data, now):
    if packet["sign_out_deadline"] is not None:
        seconds = max(0, ceil(packet["sign_out_deadline"] - now))
        return f"Sign-out in {clock(seconds)[3:]}", "red"
    if data["stopped"]:
        return "Stopped by parent", "red"
    if data["network"] == "error":
        return "Check with parent", "red"
    if data["network"] == "blocked":
        return "Internet paused", "red"
    if data["network"] == "save_grace":
        return "Time's up · Save now", "red"
    if data["restore_in"]:
        return f"Access for {clock(data['restore_in'])}", "blue"
    if data["paused"]:
        return "Free until midnight", "blue"
    state = packet["state"]
    if state == "outside_hours":
        return "Outside hours", "red"
    if data["remaining"] == 0:
        return "Time's up", "red"
    status = {"active": "Timer running", "afk": "Away · Timer paused", "exempt": "Timer paused",
              "gpu_idle": "Timer paused", "signal_unavailable": "Checking activity"}.get(state, "Timer paused")
    limit = min(data["remaining"], data["curfew_in"])
    if limit <= 600:
        if data["curfew_in"] < data["remaining"]:
            status = f"Hours end in {clock(limit)[3:]}"
        return status, "orange" if limit <= 300 else "yellow"
    return status, "green" if state == "active" else "grey"


def child_view(packet, now):
    data = packet["tray"]
    status, color = _condition(packet, data, now)
    week = tuple((DAYS[i], f"{hours(day['start'])} – {hours(day['end'])}",
                  duration(day["allowance"]), MODES[day["mode"]]) for i, day in data["week"])
    return TrayView(
        " ".join(data["name"].split()), DAYS[data["today"]], clock(data["remaining"]),
        clock(data["used"]), clock(data["allowance"]),
        min(1, data["remaining"] / max(1, data["allowance"])), status, color,
        NETWORK[data["network"]], week, data.get("request_status", "Requests disabled"),
        data.get("overlay_sound", True), data.get("sound_error", False),
    )


class TrayFeed:
    """Single latest value, no backlog. Explorer must never block metering or warnings."""

    def __init__(self):
        self.view = None
        self.locked = False
        self.status = None
        self.stop = Event()
        self.thread = None
        self.sound_changes = Queue(maxsize=1)
        self.sound_in_flight = False
        self.requests = Queue(maxsize=1)
        self.in_flight = False

    @property
    def sending(self):
        return self.in_flight or not self.requests.empty()

    @property
    def saving_sound(self):
        return self.sound_in_flight or not self.sound_changes.empty()

    def toggle_sound(self):
        if self.locked or not self.view or self.saving_sound:
            return
        try:
            self.sound_changes.put_nowait(not self.view.overlay_sound)
        except Full:
            pass

    def take_sound_change(self):
        try:
            enabled = self.sound_changes.get_nowait()
        except Empty:
            return None
        if self.locked:
            return None
        self.sound_in_flight = True
        return enabled

    def ask(self, minutes):
        if (self.locked or not self.view or self.view.request_status or self.sending
                or type(minutes) is not int or minutes not in REQUEST_MINUTES):
            return
        try:
            self.requests.put_nowait(minutes)
        except Full:
            return

    def take_request(self):
        try:
            minutes = self.requests.get_nowait()
        except Empty:
            return None
        self.in_flight = True
        return minutes

    def update(self, packet, now):
        if self.stop.is_set():
            return
        try:
            self.view = child_view(packet, now)
            self.sound_in_flight = False
            self.in_flight = False
            if self.thread is None:
                self.status = "Starting"
                worker = Thread(target=self._run, name="Child tray", daemon=True)
                worker.start()
                self.thread = worker
        except Exception as error:
            self.failed(error)

    def _run(self):
        try:
            from .tray_windows import run
            run(self)
        except Exception as error:
            self.failed(error)

    def failed(self, error):
        code = getattr(error, "winerror", None)
        reason = f"Windows {code}" if code else type(error).__name__
        self.status = f"Unavailable ({reason})"
        self.stop.set()

    def close(self):
        self.stop.set()
        if self.thread:
            self.thread.join(timeout=0.3)
