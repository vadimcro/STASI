# Project: STASI
# Date: 2026-12-22
# Author: Vadim K.Riez

"""Coordinate desktop notices and their lifetimes."""
from dataclasses import replace

from .model import SHORT_NOTICE_SECONDS


class Overlay:
    def __init__(self, desktop):
        self.desktop = desktop
        self.active = None

    def tick(self, elapsed, state):
        if self.active:
            notice, deadline, window, pid = self.active
            closed = notice.until_closed and (state != "allowance_used" or not self.desktop.alive(window, pid))
            if elapsed >= deadline or closed:
                self.desktop.hide()
                self.active = None

    def show(self, notice, elapsed, signals, state):
        if self.active and self.active[0].until_closed and state == "allowance_used":
            return False
        if notice.until_closed and not signals.window:
            notice = replace(notice, seconds=SHORT_NOTICE_SECONDS, until_closed=False)
        if self.desktop.show(notice, signals.window) is False:
            return False
        self.active = notice, elapsed + notice.seconds, signals.window, signals.pid
        return True

    def update_detail(self, detail):
        if self.active:
            notice, deadline, window, pid = self.active
            if notice.until_closed and detail != notice.detail:
                notice = replace(notice, detail=detail)
                self.desktop.update_notice(notice)
                self.active = notice, deadline, window, pid
