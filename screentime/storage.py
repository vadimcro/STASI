# Project: STASI
# Date: 2026-12-22
# Author: Vadim K.Riez

"""Read settings and atomically checkpoint the daily meter."""
import json
import math
import os
import tempfile
import time
from dataclasses import asdict
from datetime import date
from pathlib import Path

from .model import default_schedule, parse_schedule


def read_state(path):
    path = Path(path)
    if not path.exists():
        return default_schedule(), {}
    with path.open(encoding="utf-8") as file:
        state = json.load(file)
    if not isinstance(state, dict) or state.get("version") != 1:
        raise ValueError("Unsupported settings file version.")
    schedule = parse_schedule(state.get("schedule"))
    usage = state.get("usage")
    if not isinstance(usage, dict):
        raise ValueError("Invalid stored usage.")
    for key, seconds in usage.items():
        try:
            valid = date.fromisoformat(key).isoformat() == key and (
                type(seconds) in (float, int) and math.isfinite(seconds) and 0 <= seconds <= 86400
            )
        except (ValueError, OverflowError):
            valid = False
        if not valid:
            raise ValueError("Invalid stored usage.")
    return schedule, usage


def write_state(path, schedule, usage):
    payload = {"version": 1, "schedule": [asdict(day) for day in schedule], "usage": usage}
    write_json(path, payload, retry_replace=True)


def read_weekly_settings(path, sid):
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return None
    if not isinstance(data, dict):
        raise ValueError("Invalid saved weekly settings.")
    if data.get("sid") != sid:
        return None
    zone = data.get("zone")
    if not isinstance(zone, str) or not zone:
        raise ValueError("The saved weekly settings need a time zone.")
    return parse_schedule(data.get("schedule")), zone


def write_weekly_settings(path, sid, schedule, zone):
    write_json(path, {"sid": sid, "schedule": [asdict(day) for day in schedule], "zone": zone}, retry_replace=True)


def write_json(path, payload, *, retry_replace=False):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporary = tempfile.mkstemp(dir=path.parent, prefix="screen-time-", suffix=".tmp")
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8") as file:
            json.dump(payload, file, indent=2, allow_nan=False)
            file.write("\n")
            file.flush()
            os.fsync(file.fileno())
        if retry_replace:
            # A Windows reader can briefly prevent replacement of an existing snapshot.
            for delay in (0.025, 0.075, 0.15, 0.25):
                try:
                    os.replace(temporary, path)
                    return
                except OSError as error:
                    if getattr(error, "winerror", None) not in (5, 32, 33):
                        raise
                    time.sleep(delay)
        os.replace(temporary, path)
    finally:
        Path(temporary).unlink(missing_ok=True)
