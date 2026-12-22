# Project: STASI
# Date: 2026-12-22
# Author: Vadim K.Riez

"""Use the time zone chosen during installation for the protected schedule."""
import ctypes as c
from ctypes import wintypes as w
from datetime import datetime, timezone

from .filter_windows import ADVAPI, KERNEL
from .windows import bind


class SystemTime(c.Structure):
    _fields_ = [(name, w.WORD) for name in (
        "year", "month", "weekday", "day", "hour", "minute", "second", "millisecond",
    )]


class DynamicZone(c.Structure):
    _fields_ = [
        ("bias", w.LONG), ("standard_name", w.WCHAR * 32), ("standard_date", SystemTime),
        ("standard_bias", w.LONG), ("daylight_name", w.WCHAR * 32),
        ("daylight_date", SystemTime), ("daylight_bias", w.LONG),
        ("key", w.WCHAR * 128), ("disable_dynamic_daylight", w.BYTE),
    ]


enum_zone = bind(ADVAPI, "EnumDynamicTimeZoneInformation", w.DWORD, w.DWORD, c.POINTER(DynamicZone))
to_zone = bind(
    KERNEL, "SystemTimeToTzSpecificLocalTimeEx", w.BOOL,
    c.POINTER(DynamicZone), c.POINTER(SystemTime), c.POINTER(SystemTime),
)


def windows_time_zones():
    index = 0
    while True:
        zone = DynamicZone()
        status = enum_zone(index, c.byref(zone))
        if status == 259:  # ERROR_NO_MORE_ITEMS
            return
        if status:
            raise c.WinError(status)
        yield zone
        index += 1


class ScheduleClock:
    def __init__(self, zone):
        for candidate in windows_time_zones():
            if candidate.key == zone:
                self.zone = candidate
                return
        raise ValueError(f"Unknown Windows schedule time zone: {zone}")

    def now(self):
        return self._convert(datetime.now(timezone.utc))

    def at(self, epoch):
        return self._convert(datetime.fromtimestamp(epoch, timezone.utc))

    def _convert(self, utc):
        source = SystemTime(
            utc.year, utc.month, (utc.weekday() + 1) % 7, utc.day,
            utc.hour, utc.minute, utc.second, utc.microsecond // 1000,
        )
        result = SystemTime()
        if not to_zone(c.byref(self.zone), c.byref(source), c.byref(result)):
            raise c.WinError(c.get_last_error())
        return datetime(
            result.year, result.month, result.day, result.hour,
            result.minute, result.second, result.millisecond * 1000,
        )
