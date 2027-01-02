# Project: STASI
# Date: 2026-12-22
# Author: Vadim K.Riez

"""Schedule, activity accounting, and warning decisions independent of Windows."""
from dataclasses import asdict, dataclass
from math import ceil, isfinite

DAYS = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")
ISRAEL_ZONE = "Israel Standard Time"
MODES = ("network_only", "network_then_sign_out", "sign_out")
INPUT_WINDOW = 30.0
MAX_SAMPLE_GAP = 2.5
SAVE_GRACE = 300
SHORT_NOTICE_SECONDS = 12.5
WARNING_THRESHOLDS = (120, 300, 600)


@dataclass(frozen=True)
class Day:
    start: int
    end: int
    allowance: int
    mode: str


def default_schedule():
    return (Day(8 * 60, 21 * 60, 120, "network_then_sign_out"),) * len(DAYS)


def weekday_order(zone):
    return (6, 0, 1, 2, 3, 4, 5) if zone == ISRAEL_ZONE else tuple(range(len(DAYS)))


def parse_minutes(text, minimum=0, maximum=1440):
    if (not isinstance(text, str) or not 1 <= len(text) <= len(str(maximum))
            or not text.isascii() or not text.isdigit() or not minimum <= int(text) <= maximum):
        raise ValueError(f"Enter {minimum}–{maximum} minutes using digits 0–9 only.")
    return int(text)


def parse_schedule(payload):
    if not isinstance(payload, list) or len(payload) != len(DAYS):
        raise ValueError("Provide a schedule for all seven days.")
    schedule = []
    for name, row in zip(DAYS, payload):
        if not isinstance(row, dict) or row.keys() != {"start", "end", "allowance", "mode"}:
            raise ValueError(f"{name} requires hours, an allowance, and an action.")
        start, end, allowance, mode = (row[key] for key in ("start", "end", "allowance", "mode"))
        if any(type(value) is not int for value in (start, end, allowance)):
            raise ValueError(f"{name} requires whole minutes.")
        if not 0 <= start < end <= 1440 or not 0 <= allowance <= 1440 or mode not in MODES:
            raise ValueError(f"{name} has invalid hours, allowance, or action.")
        schedule.append(Day(start, end, allowance, mode))
    return tuple(schedule)


@dataclass(frozen=True)
class Signals:
    foreground: str = ""
    window: int = 0
    pid: int = 0
    keyboard_at: float | None = None
    mouse_at: float | None = None
    gpu: float | None = None
    exempt: bool = False
    online: bool = True
    controller_connected: bool = False
    controller_at: float | None = None


@dataclass(frozen=True)
class Notice:
    title: str
    detail: str
    seconds: float
    until_closed: bool = False
    blocked: bool = False
    tone: str | None = None

    @property
    def palette(self):
        if self.tone is not None:
            return {"extra_time": 3, "lifted": 4, "curfew": 5, "cutoff": 6,
                    "approved": 3, "declined": 6, "expired": 7}[self.tone]
        if self.blocked:
            return 1
        return 2 if self.until_closed else 0


@dataclass(frozen=True)
class Reading:
    date: str
    weekday: int
    state: str
    used: int
    remaining: int
    curfew_in: int
    foreground: str
    keyboard_recent: bool
    mouse_recent: bool
    gpu: float | None
    mode: str
    notice: Notice | None = None
    controller_recent: bool = False

    def dashboard(self):
        data = asdict(self)
        del data["notice"]
        return data


def recent(timestamp, now):
    return timestamp is not None and 0 <= now - timestamp < INPUT_WINDOW


class Meter:
    def __init__(self, schedule, usage=None):
        self.schedule = schedule
        self.usage = dict(usage or {})
        self.previous = None
        self.was_open = False
        self.warned = set()
        self.warning_date = None

    def update_schedule(self, schedule):
        self.schedule = schedule
        self.previous = None
        self.was_open = False
        self.warned.clear()

    def extend_allowance(self, date, previous, updated):
        if self.warning_date != date:
            return
        used = self.usage.get(date, 0)
        before = max(0, ceil(previous - used))
        after = max(0, ceil(updated - used))
        self.warned.difference_update(
            ("allowance", limit) for limit in WARNING_THRESHOLDS if before <= limit <= after
        )
        if not before and after:
            self.warned.discard("allowance_used")

    def sample(self, wall, elapsed, signals, *, notice_ready=True, advance_ready=True, allowance_seconds=None, suspended=False):
        date = wall.date().isoformat()
        day = self.schedule[wall.weekday()]
        second = wall.hour * 3600 + wall.minute * 60 + wall.second + wall.microsecond / 1_000_000
        start, end = day.start * 60, day.end * 60
        allowance = day.allowance * 60 if allowance_seconds is None else allowance_seconds
        used = self.usage.get(date, 0.0)
        key = recent(signals.keyboard_at, elapsed)
        mouse = recent(signals.mouse_at, elapsed)
        controller = signals.controller_connected and recent(signals.controller_at, elapsed)
        has_input = key or mouse or controller
        gpu_valid = signals.gpu is not None and isfinite(signals.gpu) and signals.gpu >= 0
        window_open = start <= second < end
        qualified = (
            not suspended and window_open and used < allowance and has_input and gpu_valid
            and signals.gpu > 0 and signals.online and signals.window != 0 and not signals.exempt
        )
        previous = self.previous
        context = (date, signals.window, signals.pid)
        if qualified and previous is not None and previous[1] == context and previous[2]:
            gap = elapsed - previous[0]
            if 0 < gap <= MAX_SAMPLE_GAP:
                used = min(allowance, used + gap)
                self.usage[date] = used
        self.previous = elapsed, context, qualified and used < allowance

        if suspended:
            state = "parent_access"
        elif not window_open:
            state = "outside_hours"
        elif used >= allowance:
            state = "allowance_used"
        elif not signals.online:
            state = "signal_unavailable"
        elif signals.exempt:
            state = "exempt"
        elif not signals.window or not has_input:
            state = "afk"
        elif not gpu_valid:
            state = "signal_unavailable"
        elif signals.gpu == 0:
            state = "gpu_idle"
        else:
            state = "active"

        remaining = max(0, ceil(allowance - used))
        until_end = max(0, ceil(end - second))
        window_ended = self.was_open and not window_open
        self.was_open = window_open
        notice = None
        if notice_ready and not suspended:
            notice = self._notice(date, state, second >= end or window_ended, remaining, until_end, day.mode, advance_ready)
        return Reading(
            date, wall.weekday(), state, int(used), remaining, until_end,
            signals.foreground, key, mouse, round(signals.gpu, 2) if gpu_valid else None,
            day.mode, notice, controller_recent=controller,
        )

    def _notice(self, date, state, curfew, remaining, until_end, mode, advance_ready):
        if date != self.warning_date:
            self.warning_date = date
            self.warned.clear()

        if curfew:
            if "curfew" not in self.warned:
                self.warned.add("curfew")
                return Notice("Allowed hours have ended", "Save and close your apps.", SHORT_NOTICE_SECONDS)
            return None
        if state == "outside_hours":
            return None
        if state == "allowance_used" and "allowance_used" not in self.warned:
            self.warned.add("allowance_used")
            if mode == "sign_out":
                return Notice("Active time is up", "Save your progress before sign-out.", SHORT_NOTICE_SECONDS)
            return Notice("Active time is up", "Save and close the current app.", SAVE_GRACE, True)

        if not advance_ready or state == "allowance_used":
            return None
        clocks = [(until_end, "until allowed hours end", "hours")]
        if remaining:
            clocks.append((remaining, "of active time left", "allowance"))
        seconds, label, clock = min(clocks, key=lambda entry: entry[0])
        threshold = next((limit for limit in WARNING_THRESHOLDS if seconds <= limit), None)
        if threshold is not None and (clock, threshold) not in self.warned:
            self.warned.update((clock, limit) for limit in WARNING_THRESHOLDS if limit >= threshold)
            minutes, seconds = divmod(seconds, 60)
            display = f"{minutes}:{seconds:02d}"
            return Notice(f"{display} {label}", "Save your progress and finish what you're doing.", SHORT_NOTICE_SECONDS)
        return None
