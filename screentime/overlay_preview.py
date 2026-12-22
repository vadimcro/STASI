# Project: STASI
# Date: 2026-12-22
# Author: Vadim K.Riez

"""Run a brief renderer test without starting the activity meter or service."""
from argparse import ArgumentParser
import os
from pathlib import Path
import sys
import time

from .model import Notice


def wait_until(desktop, deadline):
    while time.monotonic() < deadline:
        desktop.pump()
        time.sleep(0.025)


def save_report(lines, filename="Overlay diagnostic.txt"):
    root = Path(__file__).resolve().parents[1]
    local = Path(os.environ.get("LOCALAPPDATA") or Path.home()) / "HomeScreenTimePilot"
    for folder in (root, local):
        try:
            folder.mkdir(parents=True, exist_ok=True)
            path = folder / filename
            path.write_text("\n".join(lines) + "\n", encoding="utf-8")
            print(f"\nReport saved to: {path}", flush=True)
            return
        except OSError:
            continue
    print("\nThe report could not be saved. The results are printed above.", flush=True)


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--diagnostic", action="store_true", help="Report Windows window placement during the preview.")
    diagnostic = parser.parse_args().diagnostic
    if sys.platform != "win32":
        print("The DirectComposition preview runs on Windows.", file=sys.stderr)
        return 1
    from .windows import Desktop, foreground_window, pid_of, process_name

    desktop = None
    report = ["Screen Time overlay diagnostic"]
    try:
        if diagnostic:
            from .overlay_diagnostics_windows import composition_status, snapshot

            report.append(f"Desktop Window Manager composition: {composition_status()}.")
        desktop = Desktop(composed=True, capture_activity=False)
        seconds = 8 if diagnostic else 5
        print(f"Switch to the app now. The preview will appear in {seconds} seconds.", flush=True)
        wait_until(desktop, time.monotonic() + seconds)
        if desktop.locked:
            raise OSError("The desktop was locked when the preview was due.")
        foreground = foreground_window()
        name = process_name(pid_of(foreground)) or "unknown"
        notice = Notice("Screen time warning preview", "DirectComposition test. This warning lasts 10 seconds.", 10)
        desktop.show(notice, foreground)
        status = f"DirectComposition accepted the warning frame. Foreground app: {name}"
        report.append(status)
        print(status, flush=True)
        print("Check whether you can see it over the game.", flush=True)
        started = time.monotonic()
        if diagnostic:
            for checkpoint in (1, 5, 9):
                wait_until(desktop, started + checkpoint)
                lines = snapshot(desktop.hwnd, time.monotonic() - started)
                report.extend(lines)
                print("\n".join(lines), flush=True)
        wait_until(desktop, started + notice.seconds)
        desktop.hide()
        print("Preview ended.", flush=True)
        return 0
    except OSError as error:
        report.append(str(error))
        print(str(error), file=sys.stderr, flush=True)
        return 1
    finally:
        if desktop:
            desktop.close()
        if diagnostic:
            save_report(report)


if __name__ == "__main__":
    raise SystemExit(main())
