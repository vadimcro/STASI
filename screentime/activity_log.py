# Project: STASI
# Date: 2026-12-22
# Author: Vadim K.Riez

"""Compact interval and parent-action records for the dashboard reports."""
from collections import defaultdict
from contextlib import closing
from datetime import timedelta
from pathlib import Path
import sqlite3

DAYS = (3, 7, 14, 30)
CHUNK_GAP = 300
CHECKPOINT = 15
RETAIN = 31 * 86400
SCHEMA = """
CREATE TABLE IF NOT EXISTS records (
    sid TEXT NOT NULL, kind TEXT NOT NULL, start REAL NOT NULL,
    end REAL NOT NULL, amount REAL NOT NULL, app TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS report_window ON records(sid, end);
CREATE INDEX IF NOT EXISTS expiry ON records(end);
"""


class ActivityLog:
    def __init__(self, path, sid):
        self.path = Path(path)
        self.sid = sid
        self.pending = []
        self.span = None
        self.last_afk = None
        self.flush_at = 0
        self.prune_at = 0

    def observe(self, epoch, used, app, afk):
        if used > 0:
            self._interval("active", epoch - used, epoch, used, app or "Unknown app")
        elif afk and self.last_afk is not None and 0 < epoch - self.last_afk <= 3:
            self._interval("afk", self.last_afk, epoch, epoch - self.last_afk, "")
        else:
            self._finish_span()
        self.last_afk = epoch if afk else None
        if epoch >= self.flush_at:
            self.flush(epoch)

    def _interval(self, kind, start, end, amount, app):
        if self.span and (self.span[0], self.span[4]) == (kind, app) and abs(start - self.span[2]) < 1.5:
            _, first, _, used, _ = self.span
            self.span = (kind, first, end, used + amount, app)
        else:
            self._finish_span()
            self.span = (kind, start, end, amount, app)

    def _finish_span(self):
        if self.span:
            self.pending.append(self.span)
            self.span = None

    def parent_action(self, epoch, kind, amount=0):
        self.pending.append((kind, epoch, epoch, amount, ""))
        self.flush(epoch, include_span=False)

    def flush(self, epoch, *, include_span=True):
        if include_span:
            self._finish_span()
        self.flush_at = epoch + CHECKPOINT
        if not self.pending and (not self.path.exists() or epoch < self.prune_at):
            return
        with closing(sqlite3.connect(self.path, timeout=1)) as db, db:
            db.executescript(SCHEMA)
            db.executemany("INSERT INTO records VALUES (?, ?, ?, ?, ?, ?)",
                           ((self.sid, *record) for record in self.pending))
            if epoch >= self.prune_at:
                db.execute("DELETE FROM records WHERE end < ?", (epoch - RETAIN,))
        self.pending.clear()
        if epoch >= self.prune_at:
            self.prune_at = epoch + 3600

    def report(self, epoch, days, local_at):
        if days not in DAYS:
            raise ValueError("Choose 3, 7, 14, or 30 days.")
        beginning = period_start(epoch, days, local_at)
        rows = []
        if self.path.is_file():
            with closing(sqlite3.connect(self.path.as_uri() + "?mode=ro", uri=True, timeout=2)) as db:
                rows = db.execute(
                    "SELECT kind, start, end, amount, app FROM records "
                    "WHERE sid = ? AND end >= ? AND start <= ? ORDER BY start, end",
                    (self.sid, beginning, epoch),
                ).fetchall()
        report = summarize(rows, beginning, local_at)
        values = {day["date"]: day["seconds"] for day in report["daily"]}
        first = local_at(beginning).date()
        report["daily"] = [
            {"date": day, "seconds": values.get(day, 0)}
            for day in ((first + timedelta(days=index)).isoformat() for index in range(days))
        ]
        return report


def period_start(epoch, days, local_at):
    first = local_at(epoch).date() - timedelta(days=days - 1)
    low, high = int(epoch - (days + 2) * 86400), int(epoch)
    while low < high:
        middle = (low + high) // 2
        if local_at(middle).date() < first:
            low = middle + 1
        else:
            high = middle
    return low


def summarize(rows, beginning, local_at):
    chunks, afk = [], []
    apps = defaultdict(float)
    daily = defaultdict(float)
    grants = minutes = pauses = 0
    for kind, start, end, amount, app in rows:
        if kind == "grant":
            grants += 1
            minutes += amount
        elif kind == "pause":
            pauses += 1
        elif end > max(beginning, start):
            if start < beginning:
                amount *= (end - beginning) / (end - start)
                start = beginning
            if kind == "active":
                apps[app] += amount
                _join(chunks, start, end, amount, CHUNK_GAP)
                first = local_at(start).date()
                last = local_at(end).date()
                if first == last:
                    daily[first.isoformat()] += amount
                else:
                    midnight = period_start(end, 1, local_at)
                    earlier = amount * (midnight - start) / (end - start)
                    daily[first.isoformat()] += earlier
                    daily[last.isoformat()] += amount - earlier
            elif kind == "afk":
                _join(afk, start, end, amount, 0.5)

    def periods(items):
        return [{"start": local_at(first).isoformat(timespec="seconds"),
                 "end": local_at(last).isoformat(timespec="seconds"), "seconds": round(seconds)}
                for first, last, seconds in reversed(items)]

    return {
        "chunks": periods(chunks), "afk": periods(afk),
        "active_seconds": round(sum(apps.values())), "afk_seconds": round(sum(row[2] for row in afk)),
        "apps": [{"name": app, "seconds": round(seconds)}
                 for app, seconds in sorted(apps.items(), key=lambda row: (-row[1], row[0].casefold()))],
        "grants": grants, "granted_minutes": int(minutes), "granted_seconds": round(minutes * 60),
        "pauses": pauses,
        "daily": [{"date": date, "seconds": round(seconds)} for date, seconds in sorted(daily.items())],
    }


def _join(items, start, end, amount, gap):
    if items and start - items[-1][1] <= gap:
        first, last, seconds = items[-1]
        items[-1] = (first, max(last, end), seconds + amount)
    else:
        items.append((start, end, amount))
