# Project: STASI
# Date: 2026-12-22
# Author: Vadim K.Riez

"""Interpret read-only window metadata for the overlay diagnostic."""
from dataclasses import dataclass

Rect = tuple[int, int, int, int]


def overlaps(first, second):
    return (
        first is not None and second is not None
        and max(first[0], second[0]) < min(first[2], second[2])
        and max(first[1], second[1]) < min(first[3], second[3])
    )


@dataclass(frozen=True)
class Window:
    handle: int
    app: str
    rect: Rect | None
    visible: bool
    topmost: bool
    cloaked: bool | None
    monitor: int | None


def placement(overlay, foreground, stack):
    if not overlay.visible:
        return "warning window is hidden"
    if overlay.cloaked:
        return "warning window is cloaked by Windows"
    if not foreground:
        return "no foreground window"
    if overlay.handle == foreground.handle:
        return "warning unexpectedly has foreground focus"
    if overlay.monitor and foreground.monitor and overlay.monitor != foreground.monitor:
        return "warning and foreground app are on different displays"
    if overlay.rect is None or foreground.rect is None:
        return "window bounds unavailable"
    if not overlaps(overlay.rect, foreground.rect):
        return "warning rectangle does not overlap the foreground app"
    try:
        warning_rank, foreground_rank = stack.index(overlay.handle), stack.index(foreground.handle)
    except ValueError:
        return "Windows did not expose both windows in the same stack"
    return "warning is above the foreground app in Windows' stack" if warning_rank < foreground_rank else (
        "warning is behind the foreground app in Windows' stack"
    )


def rect_text(rect):
    return f"{rect[2] - rect[0]}x{rect[3] - rect[1]} at {rect[0]},{rect[1]}" if rect else "unavailable"
