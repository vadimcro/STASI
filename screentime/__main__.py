# Project: STASI
# Date: 2026-12-22
# Author: Vadim K.Riez

"""Run the Windows observe-only trial in an interactive session."""
from argparse import ArgumentParser
from pathlib import Path
from threading import Thread
import os
import sys
import time
import webbrowser

from .dashboard import make_server
from .model import Notice, Signals
from .development import Pilot
from .runtime import Overlay


def run(port, path, open_browser):
    from .windows import Desktop

    pilot = Pilot(path)
    server, url = make_server(pilot, port)
    with server:
        desktop = Desktop()
        overlay = Overlay(desktop)
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            print(f"Observe-only screen time pilot\nDashboard: {url}\nPress Ctrl+C to stop.", flush=True)
            if open_browser:
                Thread(target=webbrowser.open, args=(url,), daemon=True).start()
            previous_sample = 0.0
            preview_at = None
            signals = Signals()
            state = ""
            while True:
                desktop.pump()
                now = time.monotonic()
                overlay.tick(now, state)
                if now - previous_sample >= 1:
                    signals = desktop.sample()
                    now = time.monotonic()
                    reading = pilot.sample(now, signals)
                    state = reading.state
                    previous_sample = now
                    overlay.tick(now, state)
                    if reading.notice:
                        overlay.show(reading.notice, now, signals, state)
                if pilot.take_preview():
                    preview_at = now + 5
                if preview_at is not None and now >= preview_at:
                    notice = Notice("2:00 of active time left", "Preview · Save your progress and finish up.", 10)
                    overlay.show(notice, now, signals, state)
                    preview_at = None
                time.sleep(0.025)
        except KeyboardInterrupt:
            pass
        finally:
            server.shutdown()
            thread.join()
            pilot.close()
            desktop.close()


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=8765, help="Local dashboard port (default: 8765).")
    parser.add_argument("--state", type=Path, help="Override the local settings and usage file.")
    parser.add_argument("--open", action="store_true", help="Open the dashboard in the default browser.")
    args = parser.parse_args()
    if sys.platform != "win32":
        parser.error("This pilot needs a Windows desktop session.")
    if not 1024 <= args.port <= 65535:
        parser.error("Select a dashboard port between 1024 and 65535.")
    base = Path(os.environ.get("LOCALAPPDATA") or Path.home())
    path = args.state or base / "HomeScreenTimePilot" / "state.json"
    try:
        run(args.port, path, args.open)
    except (OSError, ValueError) as error:
        parser.exit(1, f"Screen time pilot could not run: {error}\n")


if __name__ == "__main__":
    main()
