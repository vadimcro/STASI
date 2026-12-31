# Project: STASI
# Date: 2026-12-22
# Author: Vadim K.Riez

"""Parent actions and their saved daily overrides."""
from concurrent.futures import Future, TimeoutError
from dataclasses import asdict, dataclass, replace
from datetime import date
import json
from queue import Empty, Full, Queue
import re
from secrets import token_hex

from .model import parse_schedule
from .storage import write_json

CONTROLS_NAME = "parent-controls.json"
REQUEST_MINUTES = (5, 10, 15, 30)
REQUEST_LIFETIME = 15 * 60
DECLINE_WAIT = 15 * 60
EXPIRY_WAIT = 5 * 60


@dataclass(frozen=True)
class TimeRequest:
    id: str
    minutes: int
    created: float

    def __post_init__(self):
        if (not isinstance(self.id, str) or not re.fullmatch("[0-9a-f]{32}", self.id)
                or type(self.minutes) is not int or self.minutes not in REQUEST_MINUTES
                or type(self.created) not in (float, int) or not 0 < self.created < 253402300800):
            raise ValueError("Invalid extra-time request.")

    @property
    def deadline(self):
        return self.created + REQUEST_LIFETIME


@dataclass(frozen=True)
class DayControls:
    date: str = ""
    minutes: int = 0
    restore_until: int = 0
    paused: bool = False
    stopped: bool = False
    # Preserve the last partial minute if subtraction exhausts a running meter.
    extra_seconds: int = 0
    request: TimeRequest | None = None
    retry_after: float = 0

    def __post_init__(self):
        if self.date and date.fromisoformat(self.date).isoformat() != self.date:
            raise ValueError("Invalid parent control date.")
        if (type(self.minutes) is not int or not -1440 <= self.minutes <= 1440
                or type(self.extra_seconds) is not int or not 0 <= self.extra_seconds < 60
                or type(self.restore_until) is not int or self.restore_until < 0
                or type(self.paused) is not bool or type(self.stopped) is not bool):
            raise ValueError("Invalid saved parent controls.")

    def for_date(self, date):
        return self if self.date == date else DayControls(date=date, restore_until=self.restore_until)

    def allowance_seconds(self, scheduled):
        return min(86400, max(0, (scheduled + self.minutes) * 60 + self.extra_seconds))

    def resume(self):
        return replace(self, stopped=False, paused=False, restore_until=0)

    def ask(self, minutes, epoch):
        if self.stopped or self.request or epoch < self.retry_after:
            raise ValueError("Extra-time requests are unavailable.")
        return replace(self, request=TimeRequest(token_hex(16), minutes, epoch), retry_after=0)

    def decide(self, action, request_id, *, allowance, epoch, used):
        pending = self.request
        if (self.stopped or not pending or pending.id != request_id
                or not pending.created <= epoch < pending.deadline):
            raise ValueError("This request is no longer pending.")
        if action == "decline":
            return replace(self, request=None, retry_after=epoch + DECLINE_WAIT)
        if action != "approve":
            raise ValueError("Invalid decision.")
        current = max(used, self.allowance_seconds(allowance))
        if current + pending.minutes * 60 > 86400:
            raise ValueError("The requested time would exceed the daily maximum.")
        grant = self.apply("adjust", pending.minutes, allowance=allowance, epoch=epoch, used=used)
        return replace(grant, request=None)

    def apply(self, action, value, *, allowance, epoch, used=0):
        if action == "adjust":
            current = self.allowance_seconds(allowance)
            # Match the displayed, rounded-up seconds remaining. An earlier
            # schedule reduction must never swallow a subsequent time grant.
            floor = int(used)
            if value < 0:
                updated = min(current, max(floor, current + value * 60))
            else:
                updated = min(86400, max(floor, current) + value * 60)
            minutes, seconds = divmod(updated - allowance * 60, 60)
            return replace(self, minutes=minutes, extra_seconds=seconds)
        if action == "restore":
            return replace(self, restore_until=epoch + value * 60)
        if action == "pause":
            return replace(self, paused=True, stopped=False, restore_until=0)
        if action == "stop":
            return replace(self, stopped=True, paused=False, restore_until=0, request=None)
        if action == "resume":
            return self.resume()
        raise ValueError("Unknown parent action.")


def read_parent_controls(path, sid):
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(data, dict) and data.pop("sid", None) == sid:
            pending = data.pop("request", None)
            retry = data.pop("retry_after", 0)
            controls = DayControls(**data)
            # A malformed request should never reset the underlying allowance or Kill Switch.
            if isinstance(pending, dict) and not controls.stopped:
                try:
                    return replace(controls, request=TimeRequest(**pending))
                except (TypeError, ValueError):
                    pass
            if type(retry) in (float, int) and 0 < retry < 253402300800:
                return replace(controls, retry_after=retry)
            return controls
    except (OSError, TypeError, ValueError):
        pass
    return DayControls()


def write_parent_controls(path, sid, controls):
    data = asdict(controls) | {"sid": sid}
    if not controls.extra_seconds:
        del data["extra_seconds"]
    if not controls.request:
        del data["request"]
    if not controls.retry_after:
        del data["retry_after"]
    write_json(path, data, retry_replace=True)


def clear_request_on_stop(path):
    """Return the controls file to the v0.14 format after an explicit Admin stop."""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (FileNotFoundError, ValueError):
        # Do not replace unrelated settings or impede recovery on a new or damaged install.
        return
    if isinstance(data, dict) and ("request" in data or "retry_after" in data):
        data.pop("request", None)
        data.pop("retry_after", None)
        write_json(path, data, retry_replace=True)


def resume_parent_controls(path, sid):
    controls = read_parent_controls(path, sid)
    resumed = controls.resume()
    if resumed != controls:
        write_parent_controls(path, sid, resumed)


def validate_action(action, value):
    if action in ("approve", "decline") and isinstance(value, str) and re.fullmatch("[0-9a-f]{32}", value):
        return value
    if action == "adjust" and type(value) is int and -1440 <= value <= 1440 and value:
        return value
    if action == "restore" and type(value) is int and 1 <= value <= 120:
        return value
    if action in ("pause", "resume", "stop") and value is None:
        return None
    if action == "schedule" and isinstance(value, dict) and set(value) == {"zone", "schedule"}:
        if isinstance(value["zone"], str) and 0 < len(value["zone"]) <= 128:
            return parse_schedule(value["schedule"]), value["zone"]
    raise ValueError("Invalid parent action or value.")


class ParentMailbox:
    def __init__(self):
        self.pending = Queue(maxsize=8)
        self.snapshot = {}
        self.report = None

    def submit(self, action, value):
        value = validate_action(action, value)
        reply = Future()
        try:
            self.pending.put_nowait((action, value, reply))
        except Full as error:
            raise TimeoutError("The Windows service is busy. Try again.") from error
        try:
            return reply.result(timeout=5)
        except TimeoutError as error:
            if reply.cancel():
                raise TimeoutError("The Windows service did not take the action. Try again.") from error
            raise TimeoutError("The action is still being processed. Check the current status before retrying.") from error

    def requests(self):
        for _ in range(self.pending.maxsize):
            try:
                action, value, reply = self.pending.get_nowait()
            except Empty:
                return
            if reply.set_running_or_notify_cancel():
                yield action, value, reply
