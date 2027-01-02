# Project: STASI
# Date: 2026-12-22
# Author: Vadim K.Riez

"""Collect desktop activity for the installed service in the child session."""
from dataclasses import asdict, replace
from math import ceil
from pathlib import Path
import sys
import time

from .model import Notice
from .runtime import Overlay
from .tray import TrayFeed


def run(path):
    from .session_windows import Channel
    from .windows import Desktop

    channel = Channel.client(path)
    try:
        composed = Path(__file__).with_name("ScreenTimeComposition.dll").is_file()
        try:
            desktop = Desktop(composed=composed, initially_topmost=True)
        except OSError as error:
            channel.write({"error": str(error)})
            time.sleep(1)  # Give the service time to read the initialization error.
            return
        tray = TrayFeed()
        try:
            _loop(channel, desktop, tray)
        finally:
            tray.close()
            desktop.close()
    finally:
        channel.close()


def notify(notice, *, final=False):
    """One system sound per submitted notice, independent of countdown redraws."""
    try:
        import winsound
        if final or notice.until_closed or notice.title == "Active time is up":
            sound = winsound.MB_ICONHAND
        elif notice.tone in ("extra_time", "approved", "lifted") or notice.title == "Network access restored":
            sound = winsound.MB_ICONASTERISK
        else:
            sound = winsound.MB_ICONEXCLAMATION
        winsound.MessageBeep(sound)
    except (ImportError, OSError, RuntimeError):
        pass  # A muted or missing output device must not delay enforcement.


def _loop(channel, desktop, tray=None):
    overlay = Overlay(desktop)
    overlay_sound = True
    sample_at = 0.0
    sent_at = None
    signals = None
    state = ""
    target = None
    grace_deadline = None
    sign_out_deadline = None
    sign_out_reason = None
    sign_out_detail = None
    presented = None
    checked_identity = None
    checked_tray = None
    protection = {}
    checks = None
    while True:
        desktop.pump()
        if tray is not None:
            tray.locked = desktop.locked
        now = time.monotonic()
        if sign_out_detail is None:
            overlay.tick(now, state)
        if sent_at is not None:
            packet = channel.read()
            if packet is not None:
                overlay_sound = (packet.get("tray") or {}).get("overlay_sound", True) is not False
                if tray is not None and packet.get("tray"):
                    tray.update(packet, now)
                identity = packet.get("check_identity")
                if identity is not None and identity != checked_identity:
                    checked_identity = identity
                    try:
                        from .protection_check_windows import desktop_checks
                        protection = desktop_checks(identity)
                    except (OSError, ImportError, ValueError):
                        protection = {"Desktop protection": "Not verified"}
                    checks = protection
                if tray is not None and tray.status and (checks is not None or tray.status != checked_tray):
                    checked_tray = tray.status
                    checks = protection | {"Child tray": checked_tray}
                state = packet["state"]
                if target and not packet["target"]:
                    desktop.hide()
                    overlay.active = None
                target = packet["target"]
                grace_deadline = packet["grace_deadline"]
                sign_out_deadline = packet["sign_out_deadline"]
                sign_out_reason = packet.get("sign_out_reason")
                if sign_out_deadline is None and sign_out_detail is not None:
                    desktop.hide()
                    sign_out_detail = None
                overlay.tick(now, state)
                if packet["notice"] and sign_out_deadline is None:
                    notice = Notice(**packet["notice"])
                    if grace_deadline is not None and notice.until_closed:
                        notice = replace(notice, detail=grace_detail(grace_deadline, now))
                    if overlay.show(notice, now, signals, state):
                        presented = notice.title
                        if overlay_sound:
                            notify(notice)
                sent_at = None
            elif now - sent_at > 4:
                raise TimeoutError("The Windows service did not respond.")
        if sign_out_deadline is not None:
            detail = f"Save your work. Windows signs out in {countdown(sign_out_deadline, now)}."
            if (sign_out_reason, detail) != sign_out_detail:
                curfew = sign_out_reason == "curfew"
                title = {"curfew": "Outside allowed hours", "parent": "A parent ended this session"}
                notice = Notice(title.get(sign_out_reason, "Windows sign-out"), detail, 60,
                                blocked=True, tone="curfew" if curfew else None)
                if sign_out_detail is None:
                    overlay.active = None
                    if desktop.show(notice, signals.window) is not False:
                        presented = notice.title
                        sign_out_detail = sign_out_reason, detail
                        if overlay_sound:
                            notify(notice, final=True)
                else:
                    desktop.update_notice(notice)
                    sign_out_detail = sign_out_reason, detail
        elif grace_deadline is not None:
            overlay.update_detail(grace_detail(grace_deadline, now))
        if sent_at is None:
            finished = target if target and not desktop.alive(*target) else None
            grace_ended = grace_deadline is not None and now >= grace_deadline
            if now >= sample_at:
                signals = desktop.sample()
                sample_at = now + 1
            elif not finished and not grace_ended:
                time.sleep(0.025)
                continue
            message = {"signals": asdict(signals), "closed": finished, "presented": presented, "checks": checks}
            if tray is not None:
                sound = tray.take_sound_change()
                if sound is not None:
                    message["overlay_sound"] = sound
                minutes = tray.take_request()
                if minutes is not None and not desktop.locked:
                    message["request_minutes"] = minutes
            channel.write(message)
            checks = None
            presented = None
            sent_at = now
        time.sleep(0.025)


def countdown(deadline, now):
    minutes, seconds = divmod(max(0, ceil(deadline - now)), 60)
    return f"{minutes}:{seconds:02d}"


def grace_detail(deadline, now):
    return f"Save now. Internet pauses on close or in {countdown(deadline, now)}."


if __name__ == "__main__":
    if len(sys.argv) != 2:
        raise SystemExit("The Windows service starts the session helper.")
    run(sys.argv[1])
