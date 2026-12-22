# Project: STASI
# Date: 2026-12-22
# Author: Vadim K.Riez

"""Compare creation-time and show-time topmost placement on the same desktop."""
from contextlib import ExitStack
import sys
import time

from .model import Notice
from .overlay_preview import save_report, wait_until


def yes_no(value):
    return "yes" if value else "no"


def try_warning(desktop, label, title, created, report):
    from .overlay_diagnostics_windows import is_topmost, snapshot
    from .windows import foreground_window

    report.append(f"\n{label} — {title}")
    try:
        if desktop.locked:
            raise OSError("The desktop was locked when this warning was due.")
        before = is_topmost(desktop.hwnd)
        notice = Notice(title, "Screen time overlay visibility test.", 8)
        desktop.show(notice, foreground_window())
        after = is_topmost(desktop.hwnd)
        started = time.monotonic()
        report.append(f"Topmost before showing: {yes_no(before)}.")
        report.extend(snapshot(desktop.hwnd, 0))
        wait_until(desktop, started + 2)
        report.extend(snapshot(desktop.hwnd, time.monotonic() - started))
        wait_until(desktop, started + 7)
        later = is_topmost(desktop.hwnd)
        report.extend(snapshot(desktop.hwnd, time.monotonic() - started))
        wait_until(desktop, started + notice.seconds)
        return (
            f"{label}: topmost at creation {yes_no(created)}, immediately after show "
            f"{yes_no(after)}, seven seconds later {yes_no(later)}."
        )
    except OSError as error:
        report.append(str(error))
        return f"{label}: Windows error — {error}"
    finally:
        desktop.hide()


def main():
    if sys.platform != "win32":
        print("The overlay comparison runs on Windows.", file=sys.stderr)
        return 1
    from .overlay_diagnostics_windows import composition_status, is_topmost
    from .windows import Desktop

    report = ["Screen Time overlay A/B test", f"Desktop Window Manager composition: {composition_status()}."]
    summaries = []
    try:
        with ExitStack() as resources:
            windows = []
            for label, title, initially_topmost in (
                ("A", "A · Topmost at show time", False),
                ("B", "B · Topmost at creation", True),
            ):
                desktop = Desktop(composed=True, capture_activity=False, initially_topmost=initially_topmost)
                resources.callback(desktop.close)
                windows.append((desktop, label, title, is_topmost(desktop.hwnd)))

            print("Switch to maximized Firefox within 8 seconds and leave it in front for 30 seconds.", flush=True)
            print("If a warning is visible, note whether its title starts with A or B.", flush=True)
            wait_until(windows[0][0], time.monotonic() + 8)
            for desktop, label, title, created in windows:
                summaries.append(try_warning(desktop, label, title, created, report))
                wait_until(desktop, time.monotonic() + 1)

        print("\nOverlay comparison results", flush=True)
        for summary in summaries:
            print(summary, flush=True)
        print("Please report which warning you actually saw over Firefox.", flush=True)
        report[2:2] = ["", *summaries]
        return 0
    except OSError as error:
        report.append(str(error))
        print(str(error), file=sys.stderr, flush=True)
        return 1
    finally:
        save_report(report, "Overlay A-B result.txt")


if __name__ == "__main__":
    raise SystemExit(main())
