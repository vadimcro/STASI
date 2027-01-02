# Project: STASI
# Date: 2026-12-28
# Author: Vadim K.Riez

"""Child popup layout in 96-DPI units, shared by the Windows renderer and layout tests."""
from .tray import CHILD_TITLE, COLORS
from .parent_controls import REQUEST_MINUTES

WIDTH, HEIGHT = 420, 462
ICON_SIZE = 24
INK, MUTED, GREEN = "#182d26", "#53695f", "#206449"
LINE, WHITE = "#d5e2db", "#ffffff"
SWITCH, REQUEST, CLOSE, SOUND = 1, 2, 3, 4
BUTTONS = {SWITCH: (18, 402, 178, 42), REQUEST: (206, 402, 196, 42),
           CLOSE: (370, 10, 32, 32), SOUND: (18, 352, 384, 38)}
CHOICES = {minutes: (18 + i % 2 * 198, 148 + i // 2 * 68, 186, 54)
           for i, minutes in enumerate(REQUEST_MINUTES)}


def caption(key, weekly, selection=None, status="", sound=True, saving=False, error=False):
    if key == SOUND:
        state = "On" if sound else "Off"
        return "Overlay sounds, " + ("Saving…" if saving else state + (" (save error)" if error else ""))
    if key in CHOICES:
        return f"+{key} min"
    if key == REQUEST and status:
        return status
    if selection and key != CLOSE:
        return "Cancel" if key == SWITCH else "Send request"
    return {SWITCH: "Back to today" if weekly else "Weekly schedule",
            REQUEST: "Request extra time", CLOSE: "Close"}[key]


def placement(work, anchor, dpi):
    """Keep the entire popup in the work area, including top and side taskbars."""
    left, top, right, bottom = work
    x, y = anchor
    scale = min(dpi / 96, (right - left) / (WIDTH + 16), (bottom - top) / (HEIGHT + 16))
    if scale <= 0:
        raise ValueError("Invalid tray work area")
    width, height, gap = (round(value * scale) for value in (WIDTH, HEIGHT, 8))
    x = min(right - gap - width, max(left + gap, x - width // 2))
    y = y - gap - height if y >= (top + bottom) / 2 else y + gap
    y = min(bottom - gap - height, max(top + gap, y))
    return x, y, width, height, scale


def draw_button(p, key, weekly, pressed, focused, selection=None, status="Requests disabled",
                sound=True, saving=False, error=False):
    _, _, width, height = CHOICES[key] if key in CHOICES else BUTTONS[key]
    if key == SOUND:
        bg = "#e2ece7" if pressed else "#f1f6f3"
        p.box(0, 0, width, height, GREEN if focused else bg, 9)
        if focused:
            p.box(2, 2, width - 4, height - 4, bg, 7, GREEN)
        label = "Overlay sounds" if not error or saving else "Couldn’t save · Try again"
        p.text(label, 12, 0, 225, height, 15, INK if not error else "#992f36", 600)
        p.text("Saving…" if saving else "On" if sound else "Off", 238, 0, 80, height, 14, MUTED, 600, "right")
        track = GREEN if sound else "#708279"
        p.box(328, 8, 44, 22, track, 11, bg)
        p.box(351 if sound else 331, 11, 16, 16, WHITE, 8, track)
    elif key == CLOSE:
        p.box(0, 0, width, height, WHITE)
        if focused:
            p.box(1, 1, width - 2, height - 2, GREEN, 8)
            p.box(3, 3, width - 6, height - 6, WHITE, 6, GREEN)
        p.text("×", 0, 0, width, height, 23, MUTED, 500, "center")
    else:
        enabled = key != REQUEST or not status
        color = ("#10422f" if pressed else GREEN) if enabled else "#edf0ee"
        text = WHITE if enabled else MUTED
        if (key in CHOICES and key != selection or key == SWITCH and selection) and not pressed:
            color, text = "#e8f2ec", GREEN
        p.box(0, 0, width, height, color, 9)
        if focused and enabled:
            p.box(2, 2, width - 4, height - 4, WHITE if text == WHITE else GREEN, 7, color)
            p.box(4, 4, width - 8, height - 8, color, 5)
        p.text(caption(key, weekly, selection, status), 0, 0, width, height, 15 if enabled else 13,
               text, 600, "center")


def draw_panel(p, view, weekly, selection=None):
    p.box(0, 0, WIDTH, HEIGHT, "#bdcfc4")
    p.box(1, 1, WIDTH - 2, HEIGHT - 2, WHITE)
    p.icon(19, 14, ICON_SIZE)
    p.text(CHILD_TITLE, 52, 9, 136, 34, 18, GREEN, 700)
    p.text(view.name, 196, 9, 165, 34, 15, MUTED, 600, "right")
    if selection:
        p.text("Request extra time", 20, 60, 380, 34, 23, INK, 700)
        p.text("How many more minutes would you like?", 20, 96, 380, 28, 16, MUTED)
        p.text(f"Ask for {selection} minutes", 20, 310, 380, 26, 16, GREEN, 650)
        p.text(f"Today’s hours stay the same ({view.schedule[1]}).", 20, 341, 380, 24, 14, MUTED)
        return
    if weekly:
        p.text("Weekly schedule", 20, 52, 380, 30, 22, INK, 700)
        columns = ((20, 95), (118, 111), (234, 60), (304, 100))
        for label, (x, width) in zip(("Day", "Hours", "Time", "At limit"), columns):
            p.text(label, x, 86, width, 22, 13, MUTED, 600)
        for index, row in enumerate(view.week):
            y = 110 + 30 * index
            today = row[0] == view.today
            if today:
                p.box(12, y, 396, 30, "#def2e6", 7)
            for value, (x, width) in zip(row, columns):
                p.text(value, x, y, width, 30, 14, GREEN if today else INK, 650 if today else 400)
        p.text("Today’s adjustments appear on the Today screen.", 20, 322, 380, 24, 13, MUTED)
        return

    # The amount is the daily balance, independent of the wall-clock closing time.
    p.box(18, 54, 384, 127, "#eef5f1", 12)
    p.text("Active time left", 34, 64, 146, 24, 16, GREEN, 600)
    p.text(view.status, 181, 64, 205, 24, 14, INK, 600, "right")
    p.text(view.remaining, 32, 86, 354, 62, 49, INK, 700)
    p.box(34, 155, 352, 9, "#d3e1da", 4, "#eef5f1", (view.fraction, COLORS[view.color]))
    for x, label, value in ((21, "Used today", view.used), (225, "Today's allowance", view.allowance)):
        p.text(label, x, 190, 174, 22, 14, MUTED)
        p.text(value, x, 211, 174, 28, 20, INK, 600)
    p.box(210, 195, 1, 39, LINE)
    p.box(20, 248, 380, 1, LINE)
    rows = ((f"{view.today} hours", view.schedule[1]), ("Internet", view.internet),
            ("At the daily limit", view.schedule[3]))
    for i, (label, value) in enumerate(rows):
        y = 256 + 29 * i
        p.text(label, 21, y, 177, 26, 15, MUTED)
        p.text(value, 201, y, 198, 26, 15, INK, 600, "right")
